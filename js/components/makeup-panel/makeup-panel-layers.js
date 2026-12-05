/**
 * aimakeup b2 -- the make-up panel's parts: the DOM helper, one row per layer (its
 * words, its switch, Edit that opens it in place), the in-place editor (drafts,
 * the count in characters, the clash with the AI's edit), and the Soul, Dreams,
 * Personality, Role and Diary layers. The System prompt layer is
 * makeup-panel-prompts.js; the panel, its scope and its doors are makeup-panel.js.
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
(function () {
    'use strict';
    var M = window.MakeupModel;

    function h(tag, attrs, kids) {
        var n = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            var v = attrs[k];
            if (v === null || v === undefined || v === false) return;
            if (k === 'text') n.textContent = v;
            else if (k === 'class') n.className = v;
            else if (k === 'hidden') n.hidden = true;
            else if (k === 'on') Object.keys(v).forEach(function (e) { n.addEventListener(e, v[e]); });
            else n.setAttribute(k, v === true ? '' : String(v));
        });
        (kids || []).forEach(function (c) {
            if (c === null || c === undefined || c === false) return;
            n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
        });
        return n;
    }
    function btn(text, attrs, onClick) {
        var a = Object.assign({ type: 'button', class: 'mkp-btn', text: text }, attrs || {});
        a.on = { click: function (e) { if (e) e.preventDefault(); onClick(e); } };
        return h('button', a);
    }
    function warn(text, attrs) {
        return h('p', Object.assign({ class: 'mkp-warn', role: 'note' }, attrs || {}), [h('span', { text: text })]);
    }

    var LABELS = { prompt: 'Base instructions', soul: 'Soul', dreams: 'Dreams', personality: 'Personality',
        role: 'Role', diary: 'Diary' };

    /* One layer: its title and words, its switch, and Edit / Done (never a second Close). */
    function layerRow(P, key, sub, sw, body, extra) {
        var open = P.open === key;
        var title = LABELS[key];
        var head = h('div', { class: 'mkp-lh' }, [
            h('span', { class: 'mkp-lt' }, [h('b', { text: title, id: P.uid + '-l-' + key }),
                h('small', { 'data-mkp-sub': '', text: sub })].concat(extra || [])),
            sw === null ? null : h('button', { type: 'button', class: 'mkp-sw', role: 'switch',
                'aria-checked': sw ? 'true' : 'false', 'aria-label': title, 'data-mkp-switch': '',
                on: { click: function () { P.switchLayer(key); } } }, [h('span', { class: 'mkp-tog', 'aria-hidden': 'true' })]),
            btn(open ? 'Done' : 'Edit', { class: 'mkp-btn mkp-ghost', 'data-mkp-edit': '',
                'aria-expanded': open ? 'true' : 'false', 'aria-label': (open ? 'Done with ' : 'Edit ') + title },
            function () { P.openLayer(open ? null : key); })
        ]);
        var err = P.errors[key] ? h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-error': '' },
            [h('span', { text: P.errors[key] })]) : null;
        var kids = [head, err];
        if (open) kids.push(h('div', { class: 'mkp-body', 'data-mkp-body': '' }, body()));
        return h('section', { class: 'mkp-l', 'data-mkp-layer': key, 'aria-labelledby': P.uid + '-l-' + key }, kids);
    }

    function draftTag(P, key, label) {
        return P.dirty(key) && P.edit !== key
            ? h('span', { class: 'mkp-tag', 'data-mkp-draft': key, text: 'Draft, not saved: ' + label }) : null;
    }

    /* The words in place: unsaved words stay a draft until Save or Cancel; a save over
     * words the AI changed meanwhile shows both and asks which to keep. */
    function editor(P, key, o) {
        var d = P.draft(key, o.text, o.name || '');
        var kids = [];
        if (P.clash[key] !== undefined) {
            kids.push(h('div', { class: 'mkp-clash', role: 'alert', 'data-mkp-clash': '' }, [
                warn('The AI changed this while you were editing. Your words are kept below; pick which to keep.'),
                h('span', { class: 'mkp-sub', text: 'Its version, just now' }),
                h('pre', { 'aria-label': 'The AI\'s version', text: P.clash[key] }),
                h('span', { class: 'mkp-sub', text: 'Your words, below' }),
                h('div', { class: 'mkp-acts' }, [
                    btn('Keep your words', { class: 'mkp-btn mkp-yes', 'data-mkp-keep-yours': '' }, function () {
                        d.base = P.clash[key];
                        delete P.clash[key];
                        save();
                    }),
                    btn('Take its version', { 'data-mkp-take-theirs': '' }, function () {
                        d.text = d.base = P.clash[key];
                        delete P.clash[key];
                        P.keepDrafts();
                        P.render();
                    })
                ])
            ]));
        }
        var name = null;
        if (o.named) {
            name = h('input', { class: 'mkp-in', 'data-mkp-name': '', maxlength: '60', autocomplete: 'off',
                'aria-label': 'Name' });
            name.value = d.name;
            name.addEventListener('input', function () { d.name = name.value; P.touch(key); });
            kids.push(h('label', { class: 'mkp-sub', text: 'Name' }), name);
        }
        var ta = h('textarea', { class: 'mkp-ta', 'data-mkp-text': '', spellcheck: 'true', 'aria-label': o.label });
        ta.value = d.text;
        var countLine = h('div', { class: 'mkp-count', 'data-mkp-count': '', 'aria-live': 'polite' });
        function paintCount() {
            var n = M.count(ta.value);
            countLine.textContent = M.countWords(n, o.max);
            countLine.classList.toggle('is-full', n >= o.max);
        }
        paintCount();
        ta.addEventListener('beforeinput', function (e) {
            // typing stops at the limit; a paste goes in and is said to be over it
            if (!/^insert(Text|LineBreak|Paragraph|CompositionText)$/.test(e.inputType || '')) return;
            var sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
            if (M.count(ta.value) - M.count(sel) >= o.max) e.preventDefault();
        });
        ta.addEventListener('input', function () { d.text = ta.value; P.touch(key); paintCount(); });
        ta.addEventListener('focus', function () { P.keepInView(ta); });
        kids.push(ta, countLine);
        if (P.editorErrors[key]) {
            kids.push(h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-editor-error': '' },
                [h('span', { text: P.editorErrors[key] })]));
        }
        function save() {
            delete P.editorErrors[key];
            var n = M.count(d.text);
            if (n > o.max) {
                return P.editorFail(key, o.label + ' is ' + M.num(n) + ' characters; the limit is '
                    + M.num(o.max) + '. Shorten it and save again.');
            }
            if (o.named && !String(d.name || '').trim()) return P.editorFail(key, 'Give it a name first.');
            var refused = o.refusal ? o.refusal(d) : '';
            if (refused) return P.editorFail(key, refused);
            var check = o.fresh ? o.fresh() : Promise.resolve(null);
            return check.then(function (fresh) {
                // the words now could not be read: nothing is written over them unseen
                if (fresh && typeof fresh === 'object') return P.editorFail(key, fresh.fail);
                if (fresh !== null && fresh !== undefined && fresh !== d.base && fresh !== d.text) {
                    P.clash[key] = fresh;
                    P.render();
                    return false;
                }
                return o.onSave(d).then(function (r) {
                    if (!r.ok) return P.editorFail(key, r.error || 'It could not be saved just now. Try again.');
                    P.dropDraft(key);
                    if (o.afterSave) o.afterSave();
                    P.render();
                    return true;
                });
            });
        }
        kids.push(h('div', { class: 'mkp-acts' }, [
            btn('Cancel', { 'data-mkp-cancel': '' }, function () {
                P.dropDraft(key);
                delete P.clash[key];
                delete P.editorErrors[key];
                if (o.afterCancel) o.afterCancel();
                P.render();
            }),
            btn(o.saveLabel || 'Save', { class: 'mkp-btn mkp-yes', 'data-mkp-save': '' }, save)
        ]));
        P.savers[key] = save;
        return h('div', { class: 'mkp-ed', 'data-mkp-editor': key }, kids);
    }

    /* ---- Soul and Dreams: its own words, the same in every chat; the switch is the scope's */
    function doc(P, kind) {
        var m = P.m();
        var docState = P.docs[kind] || { text: '', ai_edit: null };
        var text = docState.text || '';
        var on = m[kind].on;
        var what = kind === 'soul' ? 'Its character, in its own words' : 'What it hopes to do and get better at, in its own words';
        var sub = what + ' \u00b7 ' + (docState.failed ? 'Its ' + kind + ' could not be read just now'
            : !text.trim() ? (on ? 'on, but empty, so it adds nothing yet' : 'empty, so it adds nothing')
            : (on ? 'on' : 'off') + ' \u00b7 ' + M.num(M.count(text)) + ' of ' + M.num(M.DOC_MAX) + ' characters');
        var key = 'doc:' + kind;
        var extra = [P.open === kind ? null : draftTag(P, key, LABELS[kind])];
        if (docState.failed) {
            // a failed read is never "empty", and no editor opens over words not read
            extra.push(btn('Try again', { 'data-mkp-doc-retry': kind, 'aria-label': 'Read its ' + kind + ' again' },
                function () { P.readDoc(kind, true).then(function () { P.render(); }); }));
            return layerRow(P, kind, sub, on, function () {
                return [warn('Its ' + kind + ' could not be read just now, so it cannot be edited yet. Nothing was changed. '
                    + 'Try again above.', { role: 'alert' })];
            }, extra);
        }
        var ai = docState.ai_edit;
        if (ai && ai.undoable) {
            extra.push(h('p', { class: 'mkp-ai', 'data-mkp-ai-edit': kind }, [
                h('span', { text: P.name + ' changed its ' + kind + ' at ' + M.clock(ai.at) + '.' }),
                btn('Undo its change', { 'data-mkp-ai-undo': '' }, function () { P.undoAi(kind); })
            ]));
        }
        return layerRow(P, kind, sub, on, function () {
            return [
                h('p', { class: 'mkp-info', text: P.name + ' writes and keeps its ' + kind + ' itself, and you may edit it. '
                    + 'The words are the same in every chat on ' + P.name + '; the switch is what '
                    + (P.scope === 'profile' ? 'the profile' : 'this ' + P.scope) + ' decides.' }),
                editor(P, key, {
                    label: LABELS[kind], max: M.DOC_MAX, text: text,
                    fresh: function () {
                        return P.readDoc(kind).then(function (r) {
                            return r.ok ? r.text : { fail: LABELS[kind] + ' could not be read just now to check for its own '
                                + 'changes, so nothing was saved. Your words are kept here; try Save again.' };
                        });
                    },
                    onSave: function (d) { return P.writeDoc(kind, d.text, text); },
                    afterCancel: function () { P.open = null; }
                })
            ];
        }, extra);
    }

    /* ---- Personality: the library pick, New, Edit, Delete and the lock */
    function pers(P) {
        var m = P.m();
        var p = m.personality;
        var lib = P.lib;
        if (lib.error) {
            return layerRow(P, 'personality', 'The library could not be read just now', p.on, function () {
                return [h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-lib-error': '', text: lib.error }),
                    h('div', { class: 'mkp-acts' }, [btn('Try again', { 'data-mkp-lib-retry': '' }, function () { P.reloadLib(); })])];
            });
        }
        var list = lib.list || [];
        var x = list.filter(function (y) { return y.id === p.id; })[0] || null;
        var gone = !!p.id && !x;
        var sub = (p.on ? 'On' : 'Off') + ' \u00b7 ' + (x ? x.name : gone ? 'the one it used was deleted'
            : p.on ? 'none picked, so it adds nothing' : 'none picked');
        var extra = list.map(function (y) { return draftTag(P, 'pers:' + y.id, y.name); });
        return layerRow(P, 'personality', sub, p.on, function () {
            var rows = list.map(function (y) { return persRow(P, p, y); });
            var kids = [gone ? warn('The personality it used was deleted, so none is added. Pick another, or switch this off.') : null,
                h('div', { class: 'mkp-opts', role: 'radiogroup', 'aria-label': 'Personality library' }, rows)];
            if (P.edit === 'pers:new') kids.push(persEditor(P, null));
            kids.push(h('div', { class: 'mkp-acts' }, [btn('New personality', { 'data-mkp-pers-new': '' },
                function () { P.edit = 'pers:new'; P.render(); P.focusEditor('pers:new'); })]));
            return kids;
        }, extra);
    }
    function persRow(P, p, y) {
        var on = p.id === y.id;
        var lockAttr = y.locked ? 'true' : null;
        var kids = [h('button', { type: 'button', class: 'mkp-opt', role: 'radio', 'aria-checked': on ? 'true' : 'false',
            'data-mkp-pers': y.id, on: { click: function () { P.pickPers(y); } } }, [
            h('span', { class: 'mkp-dot', 'aria-hidden': 'true' }),
            h('span', {}, [h('b', { text: y.name }), h('small', { text: y.description || '' })])])];
        if (y.locked) kids.push(h('span', { class: 'mkp-src', text: 'Locked: it cannot be edited or deleted until you unlock it.' }));
        if (P.confirmDel === 'pers:' + y.id) {
            kids.push(h('div', { class: 'mkp-confirm', role: 'alertdialog', 'aria-label': 'Delete ' + y.name }, [
                h('span', { text: 'Delete ' + y.name + '? A model that uses it stops adding it.' }),
                btn('Delete', { class: 'mkp-btn mkp-danger', 'data-mkp-confirm-yes': '' }, function () { P.deletePers(y); }),
                btn('Keep it', { 'data-mkp-confirm-no': '' }, function () { P.confirmDel = null; P.render(); })]));
        }
        kids.push(h('div', { class: 'mkp-acts' }, [
            btn('Edit', { 'data-mkp-pers-edit': y.id, 'aria-label': 'Edit ' + y.name, 'aria-disabled': lockAttr,
                title: y.locked ? 'Locked: unlock it first to change it' : null }, function () {
                if (y.locked) return P.say('personality', 'The personality \'' + y.name + '\' is locked, so it cannot be changed.');
                P.edit = 'pers:' + y.id; P.render(); P.focusEditor(P.edit);
            }),
            btn('Delete', { 'data-mkp-pers-delete': y.id, 'aria-label': 'Delete ' + y.name, 'aria-disabled': lockAttr },
                function () {
                    if (y.locked) return P.say('personality', 'The personality \'' + y.name + '\' is locked, so it cannot be changed.');
                    P.confirmDel = 'pers:' + y.id; P.render();
                }),
            btn(y.locked ? 'Unlock' : 'Lock', { class: 'mkp-btn mkp-ghost', 'data-mkp-pers-lock': y.id,
                'aria-label': (y.locked ? 'Unlock ' : 'Lock ') + y.name }, function () { P.lockPers(y); })
        ]));
        if (P.edit === 'pers:' + y.id) kids.push(persEditor(P, y));
        return h('div', { class: 'mkp-item', 'data-on': on ? 'true' : 'false' }, kids);
    }
    function persEditor(P, y) {
        var key = y ? 'pers:' + y.id : 'pers:new';
        return editor(P, key, {
            label: y ? y.name : 'Your new personality', max: M.PERS_MAX, named: true,
            text: y ? y.text || '' : '', name: y ? y.name : '',
            refusal: function (d) { return d.text.trim() ? '' : 'Write how it should talk first: an empty personality adds nothing.'; },
            onSave: function (d) { return P.savePers(y, d); },
            afterSave: function () { P.edit = null; }, afterCancel: function () { P.edit = null; }
        });
    }

    /* persona c2b: the old Role row (it read roles.json) is gone; the Role part is
     * makeup-panel-persona.js roleRow, from the role files. */

    /* ---- Diary: the profile's, whatever the scope; the server checks the folder */
    function diary(P) {
        var d = P.diary || { on: false, folder: '' };
        var sub = d.on ? 'On \u00b7 writes to ' + d.folder : d.folder ? 'Off \u00b7 folder ' + d.folder : 'Off \u00b7 no folder picked yet';
        return layerRow(P, 'diary', sub, d.on, function () {
            var input = h('input', { class: 'mkp-in', 'data-mkp-diary-folder': '', autocomplete: 'off', spellcheck: 'false',
                'aria-label': 'Diary folder', placeholder: 'A folder on this computer, like C:\\Users\\you\\Documents\\AI diary' });
            input.value = P.diaryDraft !== null ? P.diaryDraft : (d.folder || '');
            input.addEventListener('input', function () { P.diaryDraft = input.value; });
            return [
                h('p', { class: 'mkp-info', text: P.name + '\'s diary: it keeps notes on its work in the folder you pick, '
                    + 'in every chat on ' + P.name + '. Off until you switch it on.' }),
                d.problem ? warn(d.problem) : null,
                h('label', { class: 'mkp-sub', text: d.folder ? 'Change folder' : 'Pick a folder' }), input,
                h('div', { class: 'mkp-acts' }, [btn(d.on ? 'Change folder' : 'Save and switch on',
                    { class: 'mkp-btn mkp-yes', 'data-mkp-diary-save': '' }, function () { P.saveDiary(true, input.value); })])
            ];
        });
    }

    window.MakeupLayers = { h: h, btn: btn, warn: warn, LABELS: LABELS, layerRow: layerRow, draftTag: draftTag,
        editor: editor, doc: doc, pers: pers, diary: diary };
})();
