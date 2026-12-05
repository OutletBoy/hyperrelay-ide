/*
 * One open Settings dialog's life: its keys, backdrop, fields, the action it
 * runs and how it ends. settings-dialog.js builds the parts and opens the
 * modal; this module answers everything the person does after that
 * (settingslift S3, addendum 1: split out of open() to keep it readable).
 *
 *   startSession(spec, parts, host, cancelValue, resolve, onSettled) -> session
 *   attachSession(session, panel, scrim)   wires the listeners, sets first focus
 *   timing  { scrimGraceMs, slowAfterMs }  the two waits, one place
 *
 * The waits: a backdrop click in the first scrimGraceMs after opening is the
 * tail of the double-click that opened the dialog, so it is ignored; an action
 * still running after slowAfterMs brings the way out back (Close and Esc) with
 * a plain line saying the change may still finish.
 */
'use strict';

var timing = { scrimGraceMs: 300, slowAfterMs: 20000 };
var SLOW_LINE = 'This is taking too long. You can close this; the change may still finish.';

function reasonOf(err) {
    var text = err && (err.message || (typeof err === 'string' ? err : ''));
    return String(text || 'Something went wrong. Nothing was changed.');
}

function fieldProblem(field) {
    var f = field.spec;
    var value = field.input.value.trim();
    if (f.required && !value) return 'Enter ' + String(f.label || f.name).toLowerCase() + '.';
    if (typeof f.validate === 'function') return f.validate(value) || null;
    return null;
}

function showFieldProblem(field, problem) {
    field.error.hidden = !problem;
    field.error.lastChild.textContent = problem || '';
    if (problem) field.input.setAttribute('aria-invalid', 'true');
    else field.input.removeAttribute('aria-invalid');
}

function showLine(node, text) {
    node.hidden = !text;
    node.lastChild.textContent = text || '';
}

/* ---- ending ---------------------------------------------------------------- */

function finish(s, value) {
    if (s.settled) return;
    s.settled = true;
    clearTimeout(s.slowTimer);
    window.removeEventListener('keydown', s.on.key, true);
    if (s.panel) s.panel.removeEventListener('keydown', s.on.fieldKey);
    if (s.scrim) s.scrim.removeEventListener('click', s.on.scrim);
    if (s.scrim) s.scrim.removeEventListener('mousedown', s.on.scrimPress);
    s.onSettled();
    s.host.close();
    s.resolve(value);
}

function cancel(s) {
    if (!s.running || s.slow) finish(s, s.cancelValue);
}

/* ---- running the action ------------------------------------------------------ */

function values(s) {
    var out = {};
    s.parts.fields.forEach(function (f) { out[f.spec.name] = f.input.value.trim(); });
    return out;
}

function validate(s) {
    var first = null;
    s.parts.fields.forEach(function (f) {
        var problem = fieldProblem(f);
        showFieldProblem(f, problem);
        if (problem && !first) first = f;
    });
    if (first) first.input.focus();
    return !first;
}

function showCancel(s, label) {
    var c = s.parts.cancel;
    if (!c) return;
    c.__text.textContent = label;
    if (!c.parentNode) s.parts.actions.insertBefore(c, s.parts.confirm);
}

function setHint(s, text) {
    var hint = s.panel && s.panel.querySelector('.modal-shortcut');
    if (!hint) return;
    if (s.hint === undefined) s.hint = hint.textContent;
    hint.textContent = text === null ? s.hint : text;
}

function markSlow(s) {
    if (!s.running || s.settled) return;
    s.slow = true;
    showCancel(s, 'Close');   /* "Keep it" would promise what a running change cannot */
    setHint(s, 'Esc closes');
    showLine(s.parts.slow, SLOW_LINE);
}

function setRunning(s, on) {
    s.running = on;
    s.host.setBusy(on);
    s.parts.fields.forEach(function (f) { f.input.disabled = on; });
    var b = s.parts.confirm;
    clearTimeout(s.slowTimer);
    if (s.slow) setHint(s, null);
    s.slow = false;
    showLine(s.parts.slow, '');
    if (s.idleLabel === undefined) s.idleLabel = b.__text.textContent;   /* the label before any send */
    if (on) {
        b.style.minWidth = b.getBoundingClientRect().width + 'px';   /* the row must not jump */
        if (s.panel) s.panel.focus();
        b.disabled = true;
        b.__text.textContent = s.spec.busyLabel || 'Working...';
        if (s.parts.cancel && s.parts.cancel.parentNode) s.parts.cancel.parentNode.removeChild(s.parts.cancel);
        s.slowTimer = setTimeout(function () { markSlow(s); }, timing.slowAfterMs);
    } else {
        b.disabled = false;
        /* the answer came: the button no longer says it is busy (a failure may
         * then say Retry; a field problem keeps the dialog's own label) */
        b.__text.textContent = s.idleLabel;
        showCancel(s, s.cancelLabel);
    }
}

function run(s) {
    if (s.running || s.settled) return;
    s.submitted = true;
    var theme = s.theme;
    if (theme === 'form' && !validate(s)) return;
    var result = theme === 'form' ? values(s) : (theme === 'notice' ? undefined : true);
    if (typeof s.spec.action !== 'function') { finish(s, result); return; }
    showLine(s.parts.error, '');
    setRunning(s, true);
    Promise.resolve().then(function () {
        return s.spec.action(theme === 'form' ? result : undefined);
    }).then(function () {
        if (s.settled) return;   /* closed while slow: the change finished on its own */
        s.running = false;
        finish(s, result);
    }, function (err) {
        if (s.settled) return;   /* closed while slow: never touch the next dialog */
        setRunning(s, false);
        /* a reason about one field (err.field) is shown on that field: fix it, send again */
        var field = err && err.field ? s.parts.fields.filter(function (f) {
            return f.spec.name === err.field;
        })[0] : null;
        if (field) {
            showFieldProblem(field, reasonOf(err));
            field.input.focus();
            return;
        }
        s.parts.confirm.__text.textContent = 'Retry';
        showLine(s.parts.error, reasonOf(err));
        s.parts.confirm.focus();
    });
}

/* ---- listeners ------------------------------------------------------------------ */

function handlersFor(s) {
    return {
        key: function (ev) {
            if (ev.key !== 'Escape' && ev.key !== 'Esc') return;
            /* Esc belongs to this dialog alone: Settings, the phone sheet and the
             * chat's own Escape (which stops a stream) never see it. */
            ev.preventDefault();
            ev.stopPropagation();
            if (ev.stopImmediatePropagation) ev.stopImmediatePropagation();
            cancel(s);
        },
        fieldKey: function (ev) {
            if (ev.key !== 'Enter' || ev.isComposing) return;
            var t = ev.target;
            if (!t || !t.getAttribute || !t.getAttribute('data-dialog-field') || t.tagName === 'TEXTAREA') return;
            ev.preventDefault();
            run(s);
        },
        scrim: function (ev) {
            if (s.theme === 'form') return;   /* a stray click must not throw away typing */
            if (ev && ev.preventDefault) ev.preventDefault();
            if (Date.now() - s.openedAt < timing.scrimGraceMs) return;   /* the double-click's tail */
            cancel(s);
        },
        scrimPress: function (ev) {
            /* a press on the backdrop never takes focus out of the dialog */
            if (ev && ev.preventDefault) ev.preventDefault();
        },
        confirm: function () { run(s); },
        cancel: function () { cancel(s); }
    };
}

function bindField(s, f) {
    f.input.addEventListener('blur', function (ev) {
        if (ev.relatedTarget === s.parts.cancel || s.settled) return;
        if (s.submitted || f.input.value) showFieldProblem(f, fieldProblem(f));
    });
    f.input.addEventListener('input', function () {
        if (f.input.getAttribute('aria-invalid') === 'true') showFieldProblem(f, fieldProblem(f));
    });
}

function startSession(spec, parts, host, cancelValue, resolve, onSettled) {
    var s = {
        spec: spec, theme: spec.theme, parts: parts, host: host, cancelValue: cancelValue,
        resolve: resolve, onSettled: onSettled, panel: null, scrim: null,
        settled: false, running: false, submitted: false, slow: false, slowTimer: null,
        openedAt: Date.now(),
        cancelLabel: parts.cancel ? parts.cancel.__text.textContent : ''
    };
    s.on = handlersFor(s);
    return s;
}

function attachSession(s, panel, scrim) {
    s.panel = panel;
    s.scrim = scrim;
    s.openedAt = Date.now();
    if (panel) panel.addEventListener('keydown', s.on.fieldKey);
    if (scrim) scrim.addEventListener('click', s.on.scrim);
    if (scrim) scrim.addEventListener('mousedown', s.on.scrimPress);
    window.addEventListener('keydown', s.on.key, true);
    s.parts.confirm.addEventListener('click', s.on.confirm);
    if (s.parts.cancel) s.parts.cancel.addEventListener('click', s.on.cancel);
    s.parts.fields.forEach(function (f) { bindField(s, f); });

    /* First focus (C8): the first field of a form; Cancel on a danger
     * dialog, so a stray Enter keeps things; the action otherwise. */
    if (s.theme === 'form' && s.parts.fields.length) s.parts.fields[0].input.focus();
    else if (s.theme === 'danger' && s.parts.cancel) s.parts.cancel.focus();
    else s.parts.confirm.focus();
}

export { startSession, attachSession, timing };
