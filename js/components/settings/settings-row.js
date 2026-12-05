/*
 * One settings row: label, status, help, control, secret redaction.
 * Spec sections 6.5, 11, 12. Fable condition 1: secrets never render the value.
 * settingslift S2 (settingslift/spec.md C4, C9, "## Revision 2"): every row
 * says its state in words (settings-status.js), shows "Changed" plus its own
 * Reset when it differs from its default, and a failed save keeps a Retry.
 * B1 (addendum 4): each row numbers its saves; only the latest may paint.
 * The control itself is drawn by settings-controls.js. Styles: settings-row.css.
 */
'use strict';

import { applySetting, readPrev, primeStores, isPrimed, resetSection } from './settings-save.js';
import { showToast, dismissToast } from './settings-undo.js';
import { getSetting } from './settings-registry.js';
import { setSaveState, setRowState, setChanged, sentence, nextId } from './settings-status.js';
import { paintEmptyState, wrapSurfaceCard, mountSurface } from './settings-shelf.js';
import { paintControl, fingerprintSecret } from './settings-controls.js';
import { confirm as askInDialog } from './settings-dialog.js';

var HELP_LINE_CHARS = 72;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

function oneLineHelp(text) {
    var s = String(text || '').replace(/\s+/g, ' ').trim();
    if (!s) return '';
    var period = s.indexOf('. ');
    var clip = (period !== -1 && period + 1 <= HELP_LINE_CHARS)
        ? s.slice(0, period + 1)
        : s;
    if (clip.length > HELP_LINE_CHARS) {
        var cut = clip.lastIndexOf(' ', HELP_LINE_CHARS);
        clip = clip.slice(0, cut > 40 ? cut : HELP_LINE_CHARS).replace(/[.,;:\s]+$/, '') + '...';
    }
    return clip;
}

function isLongHelp(text) {
    var full = String(text || '').replace(/\s+/g, ' ').trim();
    return full.length > 0 && oneLineHelp(full) !== full;
}

/* The control elements of a row: what a person operates (never its Reset). */
function controlsOf(row) {
    var control = row && row.querySelector ? row.querySelector('.hr-setting-control') : null;
    if (!control) return [];
    var out = [];
    ['button', 'select', 'input'].forEach(function (tag) {
        control.querySelectorAll(tag).forEach(function (node) {
            if (!node.getAttribute('data-row-reset')) out.push(node);
        });
    });
    return out;
}

/* Every control is described by the row's reason for being off, its help,
 * and a shown save error -- so a screen reader reads why, on focus. */
function describe(row) {
    var ids = [];
    ['[data-row-why]', '.hr-setting-why', '.hr-setting-help', '.hr-setting-error-text'].forEach(function (sel) {
        var node = row.querySelector ? row.querySelector(sel) : null;
        var shown = node && !node.hidden && !(node.parentNode && node.parentNode.hidden);
        if (shown && node.getAttribute('id')) ids.push(node.getAttribute('id'));
    });
    controlsOf(row).forEach(function (node) {
        if (ids.length) node.setAttribute('aria-describedby', ids.join(' '));
        else node.removeAttribute('aria-describedby');
    });
}

/* settingssave: a row says what happened to the save -- saved, or not saved
 * and why. S2: the same outcome drives the status pill and the live region;
 * a failure keeps its reason under the label with a Retry beside it. */
function markOutcome(row, result, desc, retry) {
    if (!row || !row.setAttribute) return;
    var copy = row.querySelector ? row.querySelector('.hr-setting-copy') : null;
    var msg = row.querySelector ? row.querySelector('.hr-setting-error') : null;
    var label = desc && desc.label;
    if (result && result.ok) {
        if (msg) msg.hidden = true;
        setSaveState(row, 'saved', { label: label });
        describe(row);
        return;
    }
    var why = (result && result.error) || 'HyperRelay could not save this.';
    if (!msg) {
        msg = el('div', 'hr-setting-error');
        (copy || row).appendChild(msg);
    }
    empty(msg);
    var glyph = el('i', 'ri-error-warning-line');
    glyph.setAttribute('aria-hidden', 'true');
    msg.appendChild(glyph);
    var said = el('span', 'hr-setting-error-text', 'Not saved: ' + why);
    said.setAttribute('id', nextId('set-err'));
    msg.appendChild(said);
    if (typeof retry === 'function') {
        var again = el('button', 'hr-set-btn hr-set-btn-ghost hr-setting-retry', 'Retry');
        again.setAttribute('type', 'button');
        again.setAttribute('data-setting-retry', '1');
        again.setAttribute('aria-label', 'Retry saving ' + (label || 'this setting'));
        again.addEventListener('click', function () { retry(); });
        msg.appendChild(again);
    }
    msg.hidden = false;
    dismissToast();
    setSaveState(row, 'error', { label: label, reason: why });
    describe(row);
    if (typeof console !== 'undefined' && console.warn) {
        console.warn('[settings] not saved:', desc && desc.id, why);
    }
}

function sameValue(a, b) {
    if (a === b) return true;
    if (a == null || b == null) return false;
    return String(a) === String(b);
}

function isParkedDesc(desc) {
    return !!(desc && (desc.comingSoon || desc.comingLater));
}

/* The row types a single default can be put back into. */
var RESETTABLE = { toggle: true, select: true, segmented: true, number: true, slider: true };

/* Changed = a known value that differs from a declared default. */
function isChanged(desc, value) {
    if (!desc || (desc.kind || 'row') !== 'row' || isParkedDesc(desc)) return false;
    var type = desc.control && desc.control.type;
    if (!RESETTABLE[type]) return false;
    if (desc.defaultValue === undefined || desc.defaultValue === null || value == null) return false;
    return !sameValue(value, desc.defaultValue);
}

function focusControl(row) {
    var first = controlsOf(row)[0];
    if (first && typeof first.focus === 'function') first.focus();
}

/* B1: a row numbers its saves. Starting one makes every earlier one stale:
 * an older answer paints nothing (pill, Changed, control, error), writes no
 * page copy (settings-save.js), and never calls onFail. `row.__retry` is the
 * latest save's Retry, so a Retry left on screen re-sends the row's latest
 * choice, never the value it was drawn for. */
function startSave(row, value, retry) {
    row.__saveSeq = (row.__saveSeq || 0) + 1;
    var seq = row.__saveSeq;
    row.__wanted = value;
    row.__retry = retry;
    var isLatest = function () { return row.__saveSeq === seq; };
    isLatest.seq = seq;
    return isLatest;
}

/* N1: what the server holds for this row, newest request first. An older
 * save that succeeds while a newer one is still on its way is still what the
 * server holds, so a later refusal puts the control back to IT, never to the
 * value from before both. A save older than one already confirmed changes
 * nothing (its answer may arrive late). */
function confirmSaved(row, seq, value, ctl) {
    if (seq <= (row.__confirmedSeq || 0)) return;
    row.__confirmedSeq = seq;
    row.__confirmed = { value: value };
    if (ctl && typeof ctl.onSaved === 'function') ctl.onSaved(value);
}

function retryLatest(row) {
    return function () { return typeof row.__retry === 'function' ? row.__retry() : null; };
}

/* Reset one row to its default: the per-row Reset (Revision 2 C4). */
function resetRow(row, desc) {
    var isLatest = startSave(row, desc.defaultValue, function () { return resetRow(row, desc); });
    setSaveState(row, 'saving', { label: desc.label });
    return applySetting(desc.id, desc.defaultValue, { isLatest: isLatest }).then(function (result) {
        if (!isLatest()) return result;
        if (!result || !result.ok) {
            markOutcome(row, result, desc, retryLatest(row));
            return result;
        }
        renderRow(row, desc, { value: desc.defaultValue });
        setSaveState(row, 'saved', {
            label: desc.label, announce: 'Reset to default: ' + desc.label + '.'
        });
        showToast(desc.label + ' reset to default.');
        focusControl(row);
        return result;
    });
}

function paintResetButton(row, desc, on) {
    var slot = row.querySelector ? row.querySelector('.hr-setting-reset-slot') : null;
    if (!slot) return;
    empty(slot);
    if (!on) return;
    var btn = el('button', 'hr-set-btn hr-set-btn-ghost hr-setting-reset-row');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-row-reset', '1');
    btn.setAttribute('aria-label', 'Reset ' + desc.label + ' to its default');
    var glyph = el('i', 'ri-arrow-go-back-line');
    glyph.setAttribute('aria-hidden', 'true');
    btn.appendChild(glyph);
    btn.appendChild(el('span', null, 'Reset'));
    btn.addEventListener('click', function () { resetRow(row, desc); });
    slot.appendChild(btn);
}

function refreshChanged(row, desc, value) {
    var on = isChanged(desc, value);
    setChanged(row, on);
    paintResetButton(row, desc, on);
}

/* One save: saving -> saved or not saved. `ctl` is the control's handle
 * (settings-controls.js): show(v), onFail(), onSaved(v). */
function commit(row, desc, value, ctl) {
    ctl = ctl || {};
    var isLatest = startSave(row, value, function () {
        var again = row.__wanted;
        if (typeof ctl.show === 'function') ctl.show(again);
        return commit(row, desc, again, ctl);
    });
    setSaveState(row, 'saving', { label: desc.label });
    return applySetting(desc.id, value, { isLatest: isLatest }).then(function (result) {
        if (!isLatest()) {
            // Painted by nothing; only remembered as what the server holds.
            if (result && result.ok) confirmSaved(row, isLatest.seq, value, ctl);
            return result;
        }
        if (result && result.cancelled) {
            // settingslift S6: "No" in a safety prompt is a choice, not a failure.
            if (typeof ctl.onFail === 'function') ctl.onFail();
            setSaveState(row, 'kept', { label: desc.label,
                announce: 'Kept: ' + desc.label + '. Nothing changed.' });
            return result;
        }
        markOutcome(row, result, desc, retryLatest(row));
        if (!result || !result.ok) {
            if (typeof ctl.onFail === 'function') ctl.onFail();
            if (row.__confirmed) refreshChanged(row, desc, row.__confirmed.value);
            return result;
        }
        confirmSaved(row, isLatest.seq, value, ctl);
        refreshChanged(row, desc, value);
        showToast(desc.label + ' saved.');
        return result;
    });
}

/* Parked or unusable: a pill beside the label and one line saying why.
 * Parked pills keep the class the compaction tests read. */
function paintWhy(row, desc, info) {
    var copy = row.querySelector ? row.querySelector('.hr-setting-copy') : null;
    var reason = null;
    if (desc.comingSoon) {
        setRowState(row, 'later', desc.comingSoonLabel || 'Coming soon', 'hr-setting-coming-soon');
    } else if (desc.comingLater) {
        setRowState(row, 'later', 'Coming later', 'hr-setting-coming-later');
        reason = desc.comingLaterLabel || null;
    } else if (info.disabled || desc.disabledReason) {
        setRowState(row, 'disabled', 'Not available');
        reason = info.disabled || desc.disabledReason;
    }
    if (reason && copy) {
        var why = el('div', 'hr-setting-why', sentence(reason));
        why.setAttribute('id', nextId('set-why-text'));
        copy.appendChild(why);
    }
}

var SCALAR = { toggle: true, select: true, segmented: true, number: true, slider: true, secret: true };

/* Rows kept in this browser only say so (plan: "Saved on this device"; each
 * owning slice turns it on for its sections -- S7 owns these). */
var DEVICE_STORES = { local: true, readaloud: true };
var SAVED_HERE_SECTIONS = { 'chat-history': true, compaction: true, speech: true,
    appearance: true, sound: true, shortcuts: true };

function paintSavedWhere(copy, desc) {
    var type = desc.control && desc.control.type;
    if ((desc.kind || 'row') !== 'row' || !SCALAR[type] || type === 'secret') return;
    if (isParkedDesc(desc) || !desc.save || !desc.save.path || !DEVICE_STORES[desc.save.store]) return;
    if (!SAVED_HERE_SECTIONS[desc.section]) return;
    var where = el('div', 'hr-setting-where');
    where.setAttribute('data-saved-where', desc.save.store);
    var glyph = el('i', 'ri-computer-line');
    glyph.setAttribute('aria-hidden', 'true');
    where.appendChild(glyph);
    where.appendChild(el('span', null, 'Saved on this device'));
    copy.appendChild(where);
}

/* A row drawn before the server stores load (the phone sheet mounts at once)
 * repaints with the stored value when they arrive. */
function repaintWhenPrimed(host, desc, painted) {
    var type = desc.control && desc.control.type;
    if (desc.kind !== 'row' || !SCALAR[type] || isPrimed()) return;
    primeStores().then(function () {
        var now;
        try { now = readPrev(desc); } catch (err) { return; }
        if (JSON.stringify(now) === JSON.stringify(painted)) return;
        if (host.getAttribute && host.getAttribute('data-setting-id') !== desc.id) return;
        renderRow(host, desc, { value: now });
    });
}

function renderRow(host, desc, opts) {
    opts = opts || {};
    if (!Object.prototype.hasOwnProperty.call(opts, 'value')) {
        try { opts.value = readPrev(desc); } catch (err) { opts.value = desc.defaultValue; }
        repaintWhenPrimed(host, desc, opts.value);
    }
    empty(host);
    // A fresh control starts from the value drawn; older answers stay ignored.
    host.__confirmed = null;
    if (!/(^| )hr-setting-row( |$)/.test(host.className || '')) {
        host.className = ((host.className || '') + ' hr-setting-row').trim();
    }
    host.setAttribute('data-setting-id', desc.id);
    host.setAttribute('data-setting-kind', desc.kind || 'row');
    host.setAttribute('data-control-type', (desc.control && desc.control.type) || 'toggle');
    // Hooks other code finds the row by (a safety notice deep-links to a review reason).
    Object.keys(desc.rowAttrs || {}).forEach(function (name) {
        host.setAttribute(name, desc.rowAttrs[name]);
    });
    host.removeAttribute('data-row-state');
    host.removeAttribute('data-modified');
    if (desc.bare) {
        // The group heading and blurb already name it; the guide is the row.
        host.setAttribute('data-setting-bare', '1');
        return host;
    }
    var copy = el('div', 'hr-setting-copy');
    var line = el('div', 'hr-setting-label-line');
    line.appendChild(el('div', 'hr-setting-label', desc.label));
    var status = el('span', 'hr-setting-status');
    status.setAttribute('data-setting-status', '1');
    line.appendChild(status);
    copy.appendChild(line);
    var fullHelp = desc.description || '';
    var help = el('div', 'hr-setting-help hr-setting-description', oneLineHelp(fullHelp));
    help.setAttribute('title', fullHelp);
    help.setAttribute('id', nextId('set-help'));
    copy.appendChild(help);
    if (isLongHelp(fullHelp)) {
        var more = el('details', 'hr-setting-more');
        more.setAttribute('data-setting-more', '1');
        var summary = el('summary', 'hr-setting-more-summary', 'More');
        more.appendChild(summary);
        var extra = el('div', 'hr-setting-more-body', fullHelp);
        extra.style.display = 'none';
        more.appendChild(extra);
        more.addEventListener('click', function () {
            var hidden = extra.style.display === 'none';
            extra.style.display = hidden ? '' : 'none';
            summary.textContent = hidden ? 'Less' : 'More';
        });
        copy.appendChild(more);
    }
    paintSavedWhere(copy, desc);
    host.appendChild(copy);
    var info = paintControl(host, desc, opts, FLOW) || {};
    if (desc.kind !== 'surface' || isParkedDesc(desc)) paintWhy(host, desc, info);
    refreshChanged(host, desc, opts.value);
    describe(host);
    return host;
}

/* What a control needs from the row to save (settings-controls.js). */
var FLOW = { commit: commit, markOutcome: markOutcome };

/* "Reset section" (B6): every resettable row goes back to its default, then
 * each row showing one is redrawn from the stored value -- the page copy the
 * writer filled from the server's answer -- and a refused row says
 * "Not saved: <reason>". `root` is where the rows are (the document). */
function rowsFor(root, id) {
    var scope = root && root.querySelectorAll ? root : document;
    return scope.querySelectorAll('[data-setting-id="' + id + '"]');
}

function resetSectionRows(sectionId, root, label) {
    return resetSection(sectionId).then(function (result) {
        var refused = Object.create(null);
        (result.failures || []).forEach(function (f) { refused[f.id] = f.error; });
        (result.rows || []).forEach(function (id) {
            var desc = getSetting(id);
            if (!desc) return;
            Array.prototype.forEach.call(rowsFor(root, id), function (row) {
                startSave(row, desc.defaultValue, function () { return resetRow(row, desc); });
                renderRow(row, desc, { value: readPrev(desc) });
                if (refused[id] !== undefined) {
                    markOutcome(row, { ok: false, error: refused[id] }, desc, retryLatest(row));
                } else {
                    setSaveState(row, 'saved', {
                        label: desc.label, announce: 'Reset to default: ' + desc.label + '.'
                    });
                }
            });
        });
        var name = label || 'This section';
        if (result.ok) {
            showToast(name + ' is back to its shipped defaults.', { noUndo: true });
        } else {
            showToast('Some settings in ' + name + ' were not reset. Each one says why.',
                { noUndo: true, tone: 'warn' });
        }
        return result;
    });
}

/* Reset section asks first, in the Settings dialog (C8, settingslift S3), and
 * the dialog runs the reset itself: a refusal keeps it open with the reason
 * and Retry; a partial reset closes it and each row says why. */
function askToResetSection(section, count, root) {
    var what = count === 1
        ? 'The one setting in ' + section.label + ' goes back to its shipped default'
        : 'The ' + count + ' settings in ' + section.label + ' go back to their shipped defaults';
    return askInDialog({
        danger: true,
        title: 'Reset ' + section.label + '?',
        consequence: what + ', and your changes to them are lost. Your other sections stay as they are.',
        confirmLabel: 'Reset section',
        busyLabel: 'Resetting...',
        cancelLabel: 'Keep settings',
        action: function () { return resetSectionRows(section.id, root || document, section.label); }
    }).catch(function () { return false; });
}

/* The toast's Undo put an old value back: redraw every row showing it. */
function onUndone(ev) {
    var d = ev && ev.detail;
    var desc = d && d.id ? getSetting(d.id) : null;
    if (!desc || typeof document === 'undefined') return;
    var rows = document.querySelectorAll('[data-setting-id="' + d.id + '"]');
    Array.prototype.forEach.call(rows, function (row) {
        renderRow(row, desc, { value: d.value });
        setSaveState(row, 'saved', { label: desc.label, announce: 'Undone: ' + desc.label + '.' });
    });
}

if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('hr-settings-undone', onUndone);
}

const api = {
    renderRow: renderRow,
    resetRow: resetRow,
    resetSectionRows: resetSectionRows,
    askToResetSection: askToResetSection,
    fingerprintSecret: fingerprintSecret,
    oneLineHelp: oneLineHelp,
    paintEmptyState: paintEmptyState,
    wrapSurfaceCard: wrapSurfaceCard,
    mountSurface: mountSurface
};

if (typeof window !== 'undefined') {
    window.SettingsRow = api;
}

export {
    renderRow,
    resetSectionRows,
    askToResetSection,
    fingerprintSecret,
    oneLineHelp,
    paintEmptyState,
    wrapSurfaceCard,
    mountSurface
};
