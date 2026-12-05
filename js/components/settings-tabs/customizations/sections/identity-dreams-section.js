/**
 * aimakeup b2: each model now has its own soul, dreams, personality, role and system
 * prompt in the make-up panel (Your models > Edit > Persona, or the chip beside the
 * chat's model). The two Settings rows the old editors held:
 *   - Saved notes: this project's saved notes (soul.json, still read before every
 *     reply) keep their editor (soul-editor.js), under one line saying a model's soul
 *     moved, with a button that opens the Persona part.
 *   - Dreams: the old shared dreams file (in the person's home, no longer read) shown
 *     read-only, with Copy into a model's Dreams (asks before replacing words there).
 * Nothing saved is deleted.
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
const DOC_MAX = 20000;

function el(tag, attrs, kids) {
    const n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
        const v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === 'text') n.textContent = v;
        else if (k === 'class') n.className = v;
        else if (k === 'onclick') n.addEventListener('click', v);
        else n.setAttribute(k, v === true ? '' : String(v));
    });
    (kids || []).forEach(function (c) {
        if (c === null || c === undefined || c === false) return;
        n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return n;
}
function button(text, attrs, onclick, primary) {
    return el('button', Object.assign({ type: 'button', text: text, onclick: onclick,
        class: 'hr-roster-btn' + (primary ? ' hr-roster-btn-primary' : '') }, attrs || {}));
}
function call(url, method, body) {
    const opts = { method: method || 'GET', headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    return fetch(url, opts).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) {
            const said = data && typeof data.error === 'string' ? data.error : '';
            return { ok: res.ok && !(data && data.ok === false), data: data || {}, error: said };
        });
    }, function () { return { ok: false, data: {}, error: '' }; });
}
function codePoints(text) { return Array.from(String(text || '')).length; }

/* ---- Saved notes: the line on top, the button to the Persona part, then the notes' editor */
function openWhoItIs() {
    // The phone's door to the Persona part is its Model sheet (the chat's model), never the
    // desktop Settings squeezed to the phone's width.
    const shell = window.PhoneShell;
    if (shell && typeof shell.isPhone === 'function' && shell.isPhone() && typeof shell.openSheet === 'function') {
        shell.openSheet('model');
        let waits = 0;
        const toWho = function () {
            const mp = window.MakeupPanel;
            const P = mp && typeof mp.current === 'function' ? mp.current() : null;
            if (P && P.door === 'phone' && P.ready) { if (P.tab !== 'who') P.setTab('who'); return; }
            if (++waits < 300) setTimeout(toWho, 50);   // the sheet reads the make-up first: up to 15 s
        };
        toWho();
        return;
    }
    const modal = window.settingsModal;
    // Settings re-mounts its sections when open() finishes its reads: the card is sought
    // only after that, or its Edit opens a dialog the re-mount then replaces, shut.
    const opened = modal && typeof modal.open === 'function'
        ? Promise.resolve(modal.open({ section: 'model-providers', settingId: 'model-providers.roster' })).catch(function () {})
        : Promise.resolve();
    const go = function (id) {
        if (id && window.MakeupPanel && typeof window.MakeupPanel.openSettingsDoor === 'function') {
            window.MakeupPanel.openSettingsDoor(id, 'who');
        }
    };
    // the chat's model when it is one the layers apply to, else the first such model
    Promise.all([call('/api/agents?include_disabled=true'), opened]).then(function (both) {
        const r = both[0];
        const list = ((r.data && r.data.agents) || []).filter(function (a) { return a.provider !== 'claude_code'; });
        const mine = list.filter(function (a) { return a.id === window.activeAgentId; })[0];
        go((mine || list[0] || {}).id);
    });
}

function renderLegacySoulSection(container) {
    if (!container) return;
    container.textContent = '';
    const host = el('div', { class: 'hr-saved-notes-editor', 'data-saved-notes-editor': '' });
    const box = el('div', { class: 'hr-makeup-moved', 'data-makeup-moved': 'soul', 'data-saved-notes': '' }, [
        el('p', { role: 'note', 'data-saved-notes-moved': '',
            text: 'A model\'s soul moved: each of your models has its own, in its Persona. These are this project\'s '
                + 'saved notes, read before every reply.' }),
        button('Open Persona', { 'data-saved-notes-open': '', 'data-makeup-moved-open': 'soul' }, openWhoItIs, true),
        host
    ]);
    container.appendChild(box);
    if (typeof window.renderSoulEditor === 'function') window.renderSoulEditor(host);
}

/* ---- Dreams: the old file shown where it truly is, and copied into a model's Dreams */
function keptLine(path) {
    return 'Nothing you saved here is deleted: the old shared dreams file stays in the shared identity folder in '
        + 'your home folder' + (path ? ' (' + path + ')' : '') + ', untouched, but it is no longer read. '
        + 'Copy anything you want to keep into a model\'s Dreams.';
}

function renderIdentityDreamsSection(container) {
    if (!container) return;
    container.textContent = '';
    const state = { text: '', path: '', ask: null };
    const kept = el('p', { 'data-makeup-moved-kept': 'dreams', text: keptLine('') });
    const body = el('div', { class: 'hr-old-dreams', 'data-old-dreams': '' });
    const box = el('div', { class: 'hr-makeup-moved', 'data-makeup-moved': 'dreams', role: 'note' }, [
        el('p', { text: 'The dreams moved: each of your models now keeps its own dreams, beside its soul, personality, '
            + 'role and base instructions, in its Persona.' }),
        kept,
        button('Open Persona', { 'data-makeup-moved-open': 'dreams' }, openWhoItIs, true),
        body
    ]);
    container.appendChild(box);

    function load() {
        body.textContent = '';
        body.appendChild(el('p', { class: 'hr-old-dreams-note', text: 'Reading the old dreams file...' }));
        call('/api/dreams').then(function (r) {
            body.textContent = '';
            if (!r.ok) {
                body.appendChild(el('p', { class: 'hr-old-dreams-note', role: 'alert', 'data-old-dreams-error': '',
                    text: 'The old dreams file could not be read just now. Nothing was changed. ' + (r.error || '') }));
                body.appendChild(button('Try again', { 'data-old-dreams-retry': '' }, load));
                return;
            }
            state.text = String(r.data.dreams_markdown || '');
            state.path = String(r.data.storage_path || '');
            kept.textContent = keptLine(state.path);
            if (!state.text.trim()) {
                body.appendChild(el('p', { class: 'hr-old-dreams-note', 'data-old-dreams-none': '',
                    text: 'There are no words in the old dreams file, so there is nothing to copy.' }));
                return;
            }
            body.appendChild(el('pre', { class: 'hr-old-dreams-text', 'data-old-dreams-text': '', tabindex: '0',
                'aria-label': 'The old dreams file, read-only', text: state.text }));
            copyRow();
        });
    }

    function copyRow() {
        const pick = el('select', { class: 'hr-old-dreams-model', 'data-old-dreams-model': '', 'aria-label': 'Which model' });
        const said = el('p', { class: 'hr-old-dreams-note', 'aria-live': 'polite', 'data-old-dreams-said': '' });
        const ask = el('div', { class: 'hr-old-dreams-ask' });
        const copy = button('Copy into its Dreams', { 'data-old-dreams-copy': '', disabled: true }, function () { start(); });
        body.append(el('div', { class: 'hr-old-dreams-row' }, [el('label', { text: 'Copy into the Dreams of' }), pick, copy]), ask, said);
        call('/api/agents?include_disabled=true').then(function (r) {
            const list = ((r.data && r.data.agents) || []).filter(function (a) { return a.provider !== 'claude_code'; });
            list.forEach(function (a) { pick.appendChild(el('option', { value: a.id, text: a.name || a.id })); });
            if (!r.ok || !list.length) {
                said.textContent = r.ok ? 'There is no model to copy into yet: add one under Your models.'
                    : 'Your models could not be read just now, so nothing can be copied yet. ' + (r.error || '');
                return;
            }
            copy.disabled = false;
        });
        function nameOf(id) {
            const o = Array.prototype.filter.call(pick.options, function (x) { return x.value === id; })[0];
            return o ? o.textContent : id;
        }
        function start() {
            const id = pick.value;
            if (!id) return;
            ask.textContent = '';
            said.textContent = '';
            const url = '/api/makeup/' + encodeURIComponent(id) + '/doc/dreams';
            call(url).then(function (r) {
                if (!r.ok) {
                    said.textContent = 'Nothing was copied: ' + nameOf(id) + '\'s Dreams could not be read just now. ' + (r.error || '');
                    return;
                }
                const now = String((r.data && r.data.text) || '');
                if (!now.trim()) { write(id, url, state.text); return; }
                ask.append(el('div', { role: 'alertdialog', 'data-old-dreams-ask': '' }, [
                    el('p', { text: nameOf(id) + '\'s Dreams already has words. Replace them with the old file, or add the '
                        + 'old file below them?' }),
                    el('div', { class: 'hr-old-dreams-row' }, [
                        button('Add below', { 'data-old-dreams-add': '' }, function () { write(id, url, now.replace(/\s+$/, '') + '\n\n' + state.text); }, true),
                        button('Replace', { 'data-old-dreams-replace': '' }, function () { write(id, url, state.text); }),
                        button('Cancel', { 'data-old-dreams-cancel': '' }, function () { ask.textContent = ''; said.textContent = 'Nothing was copied.'; })
                    ])
                ]));
                const first = ask.querySelector('[data-old-dreams-add]');
                if (first) first.focus();
            });
        }
        function write(id, url, text) {
            ask.textContent = '';
            const n = codePoints(text);
            if (n > DOC_MAX) {
                said.textContent = 'Nothing was copied: together that is ' + n.toLocaleString('en-US') + ' characters, over the '
                    + DOC_MAX.toLocaleString('en-US') + ' a model\'s Dreams can hold. Replace instead, or shorten its Dreams first.';
                return;
            }
            call(url, 'POST', { text: text }).then(function (r) {
                said.textContent = r.ok ? 'Copied into ' + nameOf(id) + '\'s Dreams. It reads them from the next reply; '
                    + 'they are edited in its Persona.'
                    : 'Nothing was copied, and its Dreams stay as they were. ' + (r.error || 'Check the connection and try again.');
            });
        }
    }
    load();
}

window.renderIdentityDreamsSection = renderIdentityDreamsSection;
window.renderLegacySoulSection = renderLegacySoulSection;

export {
    renderIdentityDreamsSection,
    renderLegacySoulSection,
};
