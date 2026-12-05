/*
 * The fields of a C8 form dialog (settings-dialog.js). Split out in
 * settingslift S4 when the "Add a key" form (spec C6) needed more than text:
 *
 *   field spec: { name, label, type, required, validate, hint, placeholder, value, maxLength,
 *                 options: [{value, label}]   type 'select'
 *                 reveal: true                a Show / Hide button for a password
 *                 link: {href, text}          a help link under the hint
 *                 onInput(value, ctx)         ctx.set(name, value), ctx.hint(name, text),
 *                                             ctx.link(name, {href, text}) }
 *
 * Every input keeps data-dialog-field="<name>"; every hint has
 * data-dialog-hint="<name>" so the page can say what it worked out ("Looks like
 * an Anthropic key, so the provider is picked for you.").
 */
'use strict';

/* modelname-b: the longest name a person types in Settings (a model, a key,
 * a key pool) -- the server refuses a longer one in words
 * (server/routes/name_cap.py, the same 60; tests/test_modelname_cap.py). */
export const NAME_CAP = 60;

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

function paintInput(f, inputId) {
    var input;
    if (f.type === 'select') {
        input = el('select', 'hr-set-dialog-input hr-set-dialog-select');
        (f.options || []).forEach(function (o) {
            var opt = el('option', null, o.label);
            opt.value = o.value;
            opt.setAttribute('value', o.value);
            input.appendChild(opt);
        });
    } else {
        input = el(f.type === 'textarea' ? 'textarea' : 'input', 'hr-set-dialog-input');
        if (f.type !== 'textarea') input.setAttribute('type', f.type || 'text');
        input.setAttribute('autocomplete', 'off');
        if (f.type === 'password') {
            // a key is not a word: no spell check, no capitals, no password manager
            input.setAttribute('spellcheck', 'false');
            input.setAttribute('autocapitalize', 'off');
            input.setAttribute('autocomplete', 'new-password');
            input.setAttribute('data-lpignore', 'true');
        }
    }
    input.id = inputId;
    input.setAttribute('data-dialog-field', f.name);
    if (f.placeholder) input.setAttribute('placeholder', f.placeholder);
    if (f.maxLength) input.setAttribute('maxlength', String(f.maxLength));
    if (f.required) input.setAttribute('aria-required', 'true');
    input.value = f.value !== undefined && f.value !== null ? String(f.value) : '';
    return input;
}

function paintReveal(input, label) {
    var b = el('button', 'hr-set-btn hr-set-btn-ghost hr-set-dialog-reveal', 'Show');
    b.setAttribute('type', 'button');
    b.setAttribute('data-dialog-reveal', input.getAttribute('data-dialog-field'));
    b.setAttribute('aria-pressed', 'false');
    b.setAttribute('aria-controls', input.id);
    b.setAttribute('aria-label', 'Show ' + String(label || 'the value').toLowerCase());
    b.addEventListener('click', function () {
        var showing = input.getAttribute('type') === 'text';
        input.setAttribute('type', showing ? 'password' : 'text');
        b.setAttribute('aria-pressed', showing ? 'false' : 'true');
        b.textContent = showing ? 'Show' : 'Hide';
        input.focus();
    });
    return b;
}

function paintFields(spec, parts, id) {
    var wrap = el('div', 'hr-set-dialog-fields');
    var hints = {};
    var inputs = {};
    var links = {};
    (spec.fields || []).forEach(function (f, i) {
        var row = el('div', 'hr-set-dialog-field');
        row.setAttribute('data-dialog-field-row', f.name);
        var inputId = id + '-f' + i;
        var label = el('label', 'hr-set-dialog-label', f.label || f.name);
        label.setAttribute('for', inputId);
        var input = paintInput(f, inputId);
        row.appendChild(label);
        if (f.reveal) {
            var line = el('div', 'hr-set-dialog-input-line');
            line.appendChild(input);
            line.appendChild(paintReveal(input, f.label));
            row.appendChild(line);
        } else {
            row.appendChild(input);
        }
        var described = [];
        var hint = el('p', 'hr-set-dialog-hint', f.hint || '');
        hint.id = inputId + '-hint';
        hint.setAttribute('data-dialog-hint', f.name);
        hint.hidden = !f.hint;
        described.push(hint.id);
        row.appendChild(hint);
        hints[f.name] = hint;
        if (f.link && f.link.href) {
            var a = el('a', 'hr-set-dialog-link', f.link.text || f.link.href);
            a.setAttribute('href', f.link.href);
            a.setAttribute('target', '_blank');
            a.setAttribute('rel', 'noopener noreferrer');
            a.setAttribute('data-dialog-link', f.name);
            row.appendChild(a);
            links[f.name] = a;
        }
        var error = el('p', 'hr-set-dialog-field-error');
        error.id = inputId + '-error';
        error.hidden = true;
        error.appendChild(glyph('ri-error-warning-line'));
        error.appendChild(el('span', null, ''));
        described.push(error.id);
        input.setAttribute('aria-describedby', described.join(' '));
        row.appendChild(error);
        wrap.appendChild(row);
        inputs[f.name] = input;
        parts.fields.push({ spec: f, input: input, error: error, row: row });
    });
    var ctx = {
        set: function (name, value) {
            if (!inputs[name] || inputs[name].value === value) return;
            inputs[name].value = value;
            // as if chosen: an old "choose one" error clears and its own hooks run
            inputs[name].dispatchEvent(new Event('input', { bubbles: true }));
        },
        hint: function (name, text) {
            if (!hints[name]) return;
            hints[name].textContent = text || '';
            hints[name].hidden = !text;
        },
        link: function (name, link) {
            if (!links[name] || !link || !link.href) return;
            links[name].setAttribute('href', link.href);
            links[name].textContent = link.text || link.href;
        },
        get: function (name) { return inputs[name] ? inputs[name].value : ''; }
    };
    parts.fields.forEach(function (field) {
        if (typeof field.spec.onInput !== 'function') return;
        var fire = function () { field.spec.onInput(field.input.value, ctx); };
        field.input.addEventListener('input', fire);
        field.input.addEventListener('change', fire);
    });
    return wrap;
}

export { paintFields };
