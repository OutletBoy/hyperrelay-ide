/*
 * C8 Settings dialog -- confirm, danger, form and notice -- built on the app's
 * one modal, js/components/modal-shell.js (no second modal system).
 * settingslift S3: docs/superpowers/audits/2026-09-22/settingslift/spec.md C8
 * and "## Revision 2"; styles in settings-dialog.css.
 *
 *   SettingsDialog.confirm(opts) -> Promise<boolean>   true once confirmed (and its action ran)
 *   SettingsDialog.form(opts)    -> Promise<object|null> the field values, or null on cancel
 *   SettingsDialog.notice(opts)  -> Promise<void>       one button; a message that needs a read
 *
 * Every Settings question goes through here instead of the browser's own
 * confirm / alert / prompt boxes (tests/settings_redesign/test_settings_dialog.py
 * scans for them). Legacy panels reach it as window.SettingsDialog.
 *
 * The open dialog's behaviour lives in settings-dialog-session.js; a form's
 * fields (select, Show toggle, help link, live hint) in settings-dialog-fields.js.
 *
 * Contract, per C8:
 * - danger names what is lost (opts.consequence) or the dialog refuses to open;
 *   focus starts on Cancel so a stray Enter never deletes anything;
 * - with opts.action the dialog runs it itself (atomic execute): Cancel leaves,
 *   the button says opts.busyLabel and is off, Esc waits -- until the action has
 *   run timing.slowAfterMs (20 s), then Close and Esc come back with a plain
 *   line; a failure keeps the dialog open with the reason and Retry; the action
 *   runs once per press;
 * - a backdrop click in the first timing.scrimGraceMs (300 ms) is ignored, so
 *   the second click of a double-click never cancels the dialog it opened;
 * - Esc cancels and runs nothing, and never reaches Settings behind it;
 * - on the phone the same dialog is a bottom sheet (CSS only).
 */
'use strict';

import { ModalShell } from '../modal-shell.js';
import { startSession, attachSession, timing } from './settings-dialog-session.js';
import { paintFields } from './settings-dialog-fields.js';

var ACTIONS_ATTR = 'data-dialog-actions';
var current = null;
var ownShell = null;
var serial = 0;

function shell() {
    if (typeof window !== 'undefined' && window.modalShell && typeof window.modalShell.open === 'function') {
        return window.modalShell;
    }
    if (!ownShell) ownShell = new ModalShell();
    return ownShell;
}

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
}

function glyph(name) {
    var i = el('i', name + ' hr-set-dialog-glyph');
    i.setAttribute('aria-hidden', 'true');
    return i;
}

function button(label, className, attr) {
    var b = el('button', 'hr-set-btn ' + className);
    b.setAttribute('type', 'button');
    b.setAttribute(attr, '1');
    var text = el('span', 'hr-set-dialog-btn-text', label);
    b.appendChild(text);
    b.__text = text;
    return b;
}

function hintFor(theme, confirmLabel, cancelLabel) {
    if (theme === 'danger') return 'Esc ' + String(cancelLabel || 'cancels').toLowerCase().replace(/^keep /, 'keeps ');
    if (theme === 'notice') return 'Esc or Enter closes';
    return 'Esc to cancel, Enter to ' + String(confirmLabel || 'confirm').toLowerCase();
}

/* ---- body parts ---------------------------------------------------------- */

function build(spec) {
    var id = 'hr-set-dialog-' + (++serial);
    var parts = { fields: [], describedBy: [] };
    var declaration = null;
    if (spec.message) {
        declaration = el('span', 'hr-set-dialog-message', spec.message);
        declaration.id = id + '-msg';
        parts.describedBy.push(declaration.id);
    }
    var body = el('div', 'hr-set-dialog-body');
    if (spec.consequence) {
        var rule = el('div', 'hr-set-dialog-rule', spec.consequence);
        rule.id = id + '-lost';
        rule.setAttribute('data-dialog-consequence', '1');
        parts.describedBy.push(rule.id);
        body.appendChild(rule);
    }
    if (spec.theme === 'form') body.appendChild(paintFields(spec, parts, id));
    var error = el('div', 'hr-set-dialog-error');
    error.setAttribute('data-dialog-error', '1');
    error.setAttribute('role', 'alert');
    error.hidden = true;
    error.appendChild(glyph('ri-error-warning-line'));
    error.appendChild(el('span', null, ''));
    body.appendChild(error);
    var slow = el('p', 'hr-set-dialog-slow');   /* shown when an action runs long */
    slow.setAttribute('data-dialog-slow', '1');
    slow.setAttribute('role', 'status');
    slow.hidden = true;
    slow.appendChild(glyph('ri-time-line'));
    slow.appendChild(el('span', null, ''));
    body.appendChild(slow);

    var actions = el('div', 'hr-set-dialog-actions');
    actions.setAttribute(ACTIONS_ATTR, '1');
    var cancel = null;
    if (spec.theme !== 'notice') {
        cancel = button(spec.cancelLabel || (spec.theme === 'danger' ? 'Keep it' : 'Cancel'),
            spec.theme === 'danger' ? 'hr-set-btn-secondary' : 'hr-set-btn-ghost', 'data-dialog-cancel');
        actions.appendChild(cancel);
    }
    var confirm = button(spec.confirmLabel || (spec.theme === 'notice' ? 'OK' : 'Confirm'),
        spec.theme === 'danger' ? 'hr-set-btn-danger-fill' : 'hr-set-btn-primary', 'data-dialog-confirm');
    actions.appendChild(confirm);

    parts.declaration = declaration;
    parts.body = body;
    parts.error = error;
    parts.slow = slow;
    parts.actions = actions;
    parts.cancel = cancel;
    parts.confirm = confirm;
    return parts;
}

/* ---- the one open dialog --------------------------------------------------- */

function panelOf() {
    var root = document.getElementById('modal-root');
    return root ? root.querySelector('.modal[role="dialog"]') : null;
}

function open(spec) {
    var theme = spec.theme;
    if (theme === 'danger' && !spec.cancelLabel) spec.cancelLabel = 'Keep it';
    var cancelValue = theme === 'form' ? null : (theme === 'notice' ? undefined : false);
    if (typeof document === 'undefined') return Promise.reject(new Error('No page to show a dialog on.'));
    if (theme === 'danger' && !String(spec.consequence || '').trim()) {
        return Promise.reject(new Error('A danger dialog must say what is lost (consequence).'));
    }
    if (current) return Promise.resolve(cancelValue);   // one question at a time

    return new Promise(function (resolve, reject) {
        var parts = build(spec);
        var host = shell();
        var session = startSession(spec, parts, host, cancelValue, resolve, function () { current = null; });
        try {
            host.open({
                title: spec.title || '',
                eyebrow: theme === 'danger' ? (spec.eyebrow || 'This cannot be undone') : (spec.eyebrow || ''),
                declaration: parts.declaration || undefined,
                body: parts.body,
                footer: parts.actions,
                shortcut: spec.hint || hintFor(theme, spec.confirmLabel, spec.cancelLabel),
                closeOnEsc: false,
                closeOnScrim: false
            });
        } catch (err) {
            reject(err);
            return;
        }
        current = session;
        var panel = panelOf();
        if (panel) {
            panel.classList.add('hr-set-dialog');
            panel.setAttribute('data-set-dialog', theme);
            // spec.kind: which family asked (the key dialogs say 'keys'), so a
            // family's own styles never reach another Settings dialog
            if (spec.kind) panel.setAttribute('data-set-dialog-kind', String(spec.kind));
            else panel.removeAttribute('data-set-dialog-kind');
            if (parts.describedBy.length) panel.setAttribute('aria-describedby', parts.describedBy.join(' '));
            var eyebrow = panel.querySelector('.modal-eyebrow');
            if (eyebrow && theme === 'danger') eyebrow.insertBefore(glyph('ri-error-warning-line'), eyebrow.firstChild);
        }
        attachSession(session, panel, document.querySelector('#modal-root .modal-scrim'));
    });
}

function confirm(opts) {
    opts = opts || {};
    return open(Object.assign({}, opts, { theme: opts.danger ? 'danger' : 'confirm' }));
}

function form(opts) {
    opts = opts || {};
    return open(Object.assign({}, opts, { theme: 'form' }));
}

function notice(opts) {
    opts = opts || {};
    return open(Object.assign({}, opts, { theme: 'notice', action: null }));
}

function isOpen() {
    return !!current;
}

var api = { confirm: confirm, form: form, notice: notice, isOpen: isOpen, timing: timing };

if (typeof window !== 'undefined') {
    window.SettingsDialog = api;
}

export { confirm, form, notice, isOpen, timing };
