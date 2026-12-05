/*
 * Undo toast + in-memory stack. Spec section 9.2. Cap 20.
 * settingslift S2 (settingslift/spec.md C11): a check glyph, the sentence,
 * then an Undo button that reads as a button; inside the Settings frame on
 * the computer, above the bar on the phone; 5 s, paused while pointed at or
 * focused. After an Undo the rows showing that setting redraw (the
 * `hr-settings-undone` event, handled in settings-row.js). Styles:
 * settings-groups.css.
 */
'use strict';

var stack = [];
var applyFn = null;

function bindApply(fn) {
    applyFn = fn;
}

function resetStack() {
    stack = [];
}

function stackLength() {
    return stack.length;
}

function pushUndo(entry) {
    if (!entry || !entry.id) return;
    stack.push({ id: entry.id, prev: entry.prev, next: entry.next });
    if (stack.length > 20) stack.shift();
}

async function undoLast() {
    if (!stack.length || typeof applyFn !== 'function') return { ok: false };
    var entry = stack.pop();
    var result = await applyFn(entry.id, entry.prev, { fromUndo: true });
    if (result && result.ok) {
        announceUndone(entry.id, entry.prev);
        return Object.assign({ id: entry.id, value: entry.prev }, result);
    }
    return result;
}

function announceUndone(id, value) {
    if (typeof document === 'undefined' || typeof document.dispatchEvent !== 'function') return;
    var detail = { id: id, value: value };
    var ev;
    if (typeof CustomEvent === 'function') {
        ev = new CustomEvent('hr-settings-undone', { detail: detail });
    } else {
        ev = { type: 'hr-settings-undone', detail: detail };
    }
    document.dispatchEvent(ev);
}

var TOAST_MS = 5000;
var UNDONE_MS = 1200;

/* Inside the open Settings frame on the computer; the page on the phone. */
function toastHost() {
    var body = document.body || document.documentElement;
    if (body && body.getAttribute && body.getAttribute('data-shell') === 'phone') return body;
    var modal = document.getElementById('settings-modal');
    var hidden = !modal || (modal.classList && modal.classList.contains('hidden'));
    var panel = !hidden && modal.querySelector ? modal.querySelector('.hr-settings-panel') : null;
    return panel || body;
}

/* A failed save must not sit under an older "saved" toast. */
function dismissToast() {
    if (typeof document === 'undefined') return;
    var existing = document.getElementById('settings-undo-toast');
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
}

function showToast(text, opts) {
    opts = opts || {};
    if (typeof document === 'undefined') return;
    var existing = document.getElementById('settings-undo-toast');
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    var bar = document.createElement('div');
    bar.setAttribute('id', 'settings-undo-toast');
    bar.className = 'hr-settings-undo-toast';
    bar.setAttribute('role', 'status');
    bar.setAttribute('aria-live', 'polite');
    // tone 'warn': something did not happen, so no tick (Reset section, B6).
    if (opts.tone === 'warn') bar.setAttribute('data-tone', 'warn');
    var glyph = document.createElement('i');
    glyph.className = (opts.tone === 'warn' ? 'ri-error-warning-line' : 'ri-check-line')
        + ' hr-settings-undo-glyph';
    glyph.setAttribute('aria-hidden', 'true');
    bar.appendChild(glyph);
    var copy = document.createElement('span');
    copy.className = 'hr-settings-undo-text';
    copy.textContent = text;
    bar.appendChild(copy);
    // noUndo: a message about nothing done has nothing to undo.
    // onUndo: the message's own Undo (the model list's reorder), not the stack.
    if (!opts.undone && !opts.noUndo) {
        var btn = document.createElement('button');
        btn.setAttribute('type', 'button');
        btn.className = 'hr-settings-undo-btn';
        btn.textContent = 'Undo';
        btn.setAttribute('aria-label', 'Undo: ' + text);
        btn.addEventListener('click', function () {
            if (typeof opts.onUndo === 'function') {
                if (bar.parentNode) bar.parentNode.removeChild(bar);
                opts.onUndo();
                return;
            }
            undoLast().then(function (result) {
                if (result && result.ok) showToast('Undone.', { undone: true });
            });
        });
        bar.appendChild(btn);
    }
    var host = toastHost();
    if (host && host.appendChild) host.appendChild(bar);
    var ms = opts.undone ? UNDONE_MS : TOAST_MS;
    var timer = null;
    var held = 0;
    function arm() {
        if (timer) clearTimeout(timer);
        timer = setTimeout(function () {
            if (!held && bar.parentNode) bar.parentNode.removeChild(bar);
        }, ms);
    }
    function hold() { held += 1; if (timer) { clearTimeout(timer); timer = null; } }
    function release() { held = Math.max(0, held - 1); if (!held) arm(); }
    bar.addEventListener('mouseenter', hold);
    bar.addEventListener('mouseleave', release);
    bar.addEventListener('focusin', hold);
    bar.addEventListener('focusout', release);
    arm();
}

const api = {
    bindApply: bindApply,
    resetStack: resetStack,
    stackLength: stackLength,
    pushUndo: pushUndo,
    undoLast: undoLast,
    showToast: showToast,
    dismissToast: dismissToast
};

if (typeof window !== 'undefined') {
    window.SettingsUndo = api;
}

export { bindApply, resetStack, stackLength, pushUndo, undoLast, showToast, dismissToast };
