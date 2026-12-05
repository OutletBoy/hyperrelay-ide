/**
 * aimakeup b2 -- the make-up panel's System prompt layer: stock (Off, Classic,
 * Default, Default safe mode, Pro, Minimum), the person's own prompts from
 * /api/prompts, each run Under stock or Alone, New, Edit, Remove, and the import
 * from a .md or .txt file -- its bytes and type checked in the page BEFORE the file
 * is read, its characters (code points) after.
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
(function () {
    'use strict';
    var M = window.MakeupModel;
    var L = window.MakeupLayers;
    var h = L.h;
    var btn = L.btn;

    function mineOf(P, id) {
        return (P.prompts.list || []).filter(function (y) { return y.id === id; })[0] || null;
    }
    function fallback(stock) { return stock === 'off' ? 'classic' : stock; }
    /* A write that did not pick a preset carries the stored pick ("" included) through. */
    function write(r, o) { return M.writePrompt(Object.assign({ raw: r.raw }, o)); }

    /* The prompt was never picked: the default layer, and no scope set it. */
    function notPicked(P, r) {
        var src = P.view && P.view.from ? P.view.from.prompt : '';
        var set = P.scope === 'profile' ? src === 'profile' : (src === 'profile' || src === 'chat' || src === 'seat');
        return !set && r.stock === 'classic' && !r.yours && !r.legacy;
    }

    function render(P) {
        var r = M.readPrompt(P.m().prompt);
        var x = r.yours ? mineOf(P, r.yours) : null;
        var gone = !!r.yours && P.prompts.loaded && !P.prompts.error && !x;
        var alone = r.how === 'alone' && (!!x || !!r.legacy);
        var label = M.presetLabel(r.stock);
        var sub;
        if (alone) sub = (x ? x.name : 'Your instructions from before') + ', alone, in place of HyperRelay\'s';
        else if (gone) sub = M.presetLabel(fallback(r.stock)) + ': the prompt it picked was removed';
        else if (r.stock === 'off' && !r.yours && !r.legacy) sub = 'Off: nothing of HyperRelay\'s, no prompt of your own';
        else sub = label + (notPicked(P, r) ? ', not picked yet' : '') + (x ? ', then ' + x.name
            : r.legacy ? ', then your instructions from before' : '');
        var extra = [alone ? h('span', { class: 'mkp-tag', text: 'Replaces HyperRelay\'s' }) : null];
        (P.prompts.list || []).forEach(function (y) { extra.push(L.draftTag(P, 'yours:' + y.id, y.name)); });
        extra.push(L.draftTag(P, 'yours:new', 'your new prompt'));
        return L.layerRow(P, 'prompt', sub, null, function () { return body(P, r, x, gone, alone); }, extra);
    }

    function body(P, r, x, gone, alone) {
        var kids = [];
        if (alone) kids.push(L.warn(M.ALONE_WARN, { 'data-mkp-alone-warn': '' }));
        if (gone) {
            var said = P.view && P.view.prompt_missing === M.PROMPT_GONE ? P.view.prompt_missing : M.PROMPT_GONE;
            kids.push(L.warn(said, { 'data-mkp-prompt-gone': '', role: 'alert' }));
        }
        var unpicked = notPicked(P, r);
        kids.push(h('div', { class: 'mkp-sub', text: 'HyperRelay\'s prompt' }));
        kids.push(h('div', { class: 'mkp-opts', role: 'radiogroup', 'aria-label': 'HyperRelay\'s prompt' }, M.PRESETS.map(function (p) {
            var on = p[0] === (alone ? 'off' : r.stock);
            var now = p[0] === 'classic' && unpicked;
            return h('button', { type: 'button', class: 'mkp-opt', role: 'radio', 'aria-checked': on ? 'true' : 'false',
                'data-mkp-stock': p[0], on: { click: function () { pickOurs(P, r, x, p[0]); } } }, [
                h('span', { class: 'mkp-dot', 'aria-hidden': 'true' }),
                h('span', {}, [h('b', { text: p[1] + (now ? ' \u00B7 in use, not picked yet' : '') }), h('small', { text: p[2] })])]);
        })));
        if (r.stock === 'off' && !r.yours && !r.legacy) kids.push(L.warn(M.OFF_BARE, { 'data-mkp-off-bare': '' }));
        if (r.legacy) kids.push(legacyBlock(P, r));
        kids.push(h('div', { class: 'mkp-sub', text: 'Your prompts' }));
        if (P.prompts.error) {
            kids.push(h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-lib-error': '', text: P.prompts.error }));
            kids.push(h('div', { class: 'mkp-acts' }, [btn('Try again', { 'data-mkp-prompts-retry': '' }, function () { P.reloadPrompts(); })]));
        } else {
            var rows = [h('button', { type: 'button', class: 'mkp-opt', role: 'radio', 'aria-checked': r.yours ? 'false' : 'true',
                'data-mkp-yours': '', on: { click: function () { pickMine(P, r, null); } } }, [
                h('span', { class: 'mkp-dot', 'aria-hidden': 'true' }),
                h('span', {}, [h('b', { text: 'None of your prompts' }), h('small', { text: 'Only HyperRelay\'s, as picked above' })])])];
            (P.prompts.list || []).forEach(function (y) { rows.push(mineRow(P, r, y)); });
            kids.push(h('div', { class: 'mkp-opts', role: 'radiogroup', 'aria-label': 'Your prompts' }, rows));
            if (P.edit === 'yours:new') kids.push(mineEditor(P, r, null));
        }
        kids.push(h('div', { class: 'mkp-acts' }, [
            btn('New prompt', { 'data-mkp-new-prompt': '' }, function () { P.edit = 'yours:new'; P.render(); P.focusEditor('yours:new'); }),
            btn('Add from a .md file', { 'data-mkp-import-pick': '' }, function () { P.reimport = null; P.pickFile(); })
        ]));
        if (P.importError) {
            kids.push(h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-import-error': '' }, [h('span', { text: P.importError })]));
        }
        return kids;
    }

    function mineRow(P, r, y) {
        var on = r.yours === y.id;
        var alone = on && r.how === 'alone';
        var n = M.count(y.text);
        var kids = [h('button', { type: 'button', class: 'mkp-opt', role: 'radio', 'aria-checked': on ? 'true' : 'false',
            'data-mkp-yours': y.id, on: { click: function () { pickMine(P, r, y); } } }, [
            h('span', { class: 'mkp-dot', 'aria-hidden': 'true' }),
            h('span', {}, [h('b', { text: y.name }), h('small', { text: y.text.trim() ? M.num(n) + ' characters' : 'Empty: it adds nothing' })])])];
        if (y.source_name) {
            kids.push(h('span', { class: 'mkp-src', 'data-mkp-src': y.id, text: 'Saved in HyperRelay from ' + y.source_name
                + (y.saved_at ? ' \u00B7 ' + M.clock(y.saved_at) : '') + '. Moving or deleting the file changes nothing here.' }));
        }
        if (on) {
            kids.push(h('div', { class: 'mkp-seg', role: 'radiogroup', 'aria-label': 'How ' + y.name + ' runs' }, [
                h('button', { type: 'button', role: 'radio', 'aria-checked': alone ? 'false' : 'true', 'data-mkp-how': 'under',
                    text: 'Under HyperRelay\'s', on: { click: function () { setHow(P, r, y, 'under'); } } }),
                h('button', { type: 'button', role: 'radio', 'aria-checked': alone ? 'true' : 'false', 'data-mkp-how': 'alone',
                    text: 'Alone', on: { click: function () { setHow(P, r, y, 'alone'); } } })]));
        }
        if (P.confirmDel === 'yours:' + y.id) {
            kids.push(h('div', { class: 'mkp-confirm', role: 'alertdialog', 'aria-label': 'Remove ' + y.name }, [
                h('span', { text: 'Remove ' + y.name + '? Where it is in use, the AI gets HyperRelay\'s prompt instead, never nothing.' }),
                btn('Remove', { class: 'mkp-btn mkp-danger', 'data-mkp-confirm-yes': '' }, function () { removeMine(P, y); }),
                btn('Keep it', { 'data-mkp-confirm-no': '' }, function () { P.confirmDel = null; P.render(); })]));
        }
        kids.push(h('div', { class: 'mkp-acts' }, [
            btn('Edit', { 'data-mkp-edit-yours': y.id, 'aria-label': 'Edit ' + y.name }, function () {
                P.edit = 'yours:' + y.id; P.render(); P.focusEditor(P.edit);
            }),
            y.source_name ? btn('Re-import', { 'data-mkp-reimport': y.id, 'aria-label': 'Re-import ' + y.name }, function () {
                P.reimport = y.id; P.pickFile();
            }) : null,
            btn('Remove', { 'data-mkp-remove': y.id, 'aria-label': 'Remove ' + y.name }, function () {
                P.confirmDel = 'yours:' + y.id; P.render();
            })
        ]));
        if (P.edit === 'yours:' + y.id) kids.push(mineEditor(P, r, y));
        return h('div', { class: 'mkp-item', 'data-on': on ? 'true' : 'false' }, kids);
    }

    function mineEditor(P, r, y) {
        var key = y ? 'yours:' + y.id : 'yours:new';
        return L.editor(P, key, {
            label: y ? y.name : 'Your new prompt', max: M.PROMPT_MAX, named: true, text: y ? y.text : '', name: y ? y.name : '',
            refusal: function (d) {
                if (y && r.yours === y.id && r.how === 'alone' && !d.text.trim()) {
                    return d.name + ' runs alone, so it cannot be empty: the AI would get no instructions at all. '
                        + 'Add its words, or switch it to Under HyperRelay\'s first.';
                }
                return '';
            },
            onSave: function (d) { return P.savePrompt(y, d); },
            afterSave: function () { P.edit = null; }, afterCancel: function () { P.edit = null; }
        });
    }

    /* Words the old "Custom instructions" knob saved: still used, shown, and offered a
     * home in Your prompts. */
    function legacyBlock(P, r) {
        return h('div', { class: 'mkp-item', 'data-mkp-legacy': '' }, [
            h('b', { text: 'Your instructions from before' }),
            h('pre', { class: 'mkp-pre', text: r.legacy }),
            h('small', { class: 'mkp-info', text: 'They still run ' + (r.how === 'alone' ? 'alone, in place of HyperRelay\'s.' : 'under HyperRelay\'s.')
                + ' Keep them in Your prompts to edit, re-use or remove them like the others.' }),
            h('div', { class: 'mkp-acts' }, [btn('Keep them in Your prompts', { 'data-mkp-legacy-keep': '' }, function () {
                M.call('/api/prompts', 'POST', { prompt: { name: 'Instructions from before', text: r.legacy } }).then(function (res) {
                    if (!res.ok) return P.say('prompt', res.error || 'They could not be kept just now. Try again.');
                    var id = res.data.prompt && res.data.prompt.id;
                    return P.reloadPrompts().then(function () {
                        P.saveLayer('prompt', write(r, { stock: r.stock, yours: id, how: r.how, legacy: '' }),
                            'Kept in Your prompts as Instructions from before.');
                    });
                });
            })])
        ]);
    }

    function pickOurs(P, r, x, v) {
        var yours = x ? x.id : r.yours;
        if (v === 'off') {
            if ((x && x.text.trim()) || r.legacy) {
                return P.saveLayer('prompt', write(r, { stock: 'off', yours: yours, how: 'alone', legacy: r.legacy }),
                    'HyperRelay\'s prompt off: ' + (x ? x.name : 'your instructions from before') + ' now run' + (x ? 's' : '') + ' alone.');
            }
            return P.saveLayer('prompt', write(r, { stock: 'off', yours: '', how: 'under', legacy: '' }), 'HyperRelay\'s prompt off.');
        }
        var wasAlone = r.how === 'alone' && (x || r.legacy);
        return P.saveLayer('prompt', M.writePrompt({ stock: v, yours: yours, how: 'under', legacy: r.legacy, picked: true }),
            M.presetLabel(v) + ' picked' + (wasAlone ? ': ' + (x ? x.name : 'your instructions from before') + ' now run'
                + (x ? 's' : '') + ' under it.' : '.'));
    }
    function pickMine(P, r, y) {
        if (!y) {
            return P.saveLayer('prompt', write(r, { stock: fallback(r.stock), yours: '', how: 'under', legacy: '' }),
                'No prompt of your own: ' + M.presetLabel(fallback(r.stock)) + ' runs.');
        }
        var alone = r.how === 'alone' && !!y.text.trim();
        return P.saveLayer('prompt', write(r, { stock: alone ? r.stock : fallback(r.stock), yours: y.id, how: alone ? 'alone' : 'under' }),
            y.name + ' picked' + (alone ? ', alone.' : ', under HyperRelay\'s.'));
    }
    /* Alone is refused for an empty prompt: never an empty prompt by accident. */
    function setHow(P, r, y, v) {
        if (v === 'alone' && !y.text.trim()) {
            return P.say('prompt', y.name + ' is empty, so it cannot run alone: the AI would get no instructions at all. '
                + 'Add its words first, or pick Off on purpose.');
        }
        if ((v === 'alone') === (r.how === 'alone')) return null;
        return P.saveLayer('prompt', write(r, { stock: v === 'alone' ? r.stock : fallback(r.stock), yours: y.id, how: v }),
            v === 'alone' ? y.name + ' now runs alone, in place of HyperRelay\'s.' : y.name + ' now runs under HyperRelay\'s.');
    }

    /* An Undo's write, then the prompts and the view read again; it resolves to the write. */
    function reread(P, u) {
        return P.reloadPrompts().then(function () { return P.reloadView(); }).then(function () { return u; });
    }
    function removeMine(P, y) {
        P.confirmDel = null;
        return M.call('/api/prompts/' + M.enc(y.id), 'DELETE').then(function (res) {
            if (!res.ok) return P.say('prompt', res.error || y.name + ' could not be removed just now. Try again.');
            return P.reloadPrompts().then(function () {
                P.reloadView();
                P.toast('Removed ' + y.name + '. Where it was in use, the AI now gets HyperRelay\'s prompt instead, never nothing.', function () {
                    return M.call('/api/prompts', 'POST', { prompt: { id: y.id, name: y.name, text: y.text,
                        source_name: y.source_name || '' } }).then(function (u) { return reread(P, u); });
                });
            });
        });
    }

    /* ---- the import. The checks on the file's type and size run BEFORE any read. */
    function onFile(P, file) {
        P.importError = '';
        P.open = 'prompt';
        var re = P.reimport;
        P.reimport = null;
        var refused = M.importFileRefusal(file);
        if (refused) { P.importError = refused; P.render(); P.reveal('[data-mkp-import-error]'); return Promise.resolve(false); }
        return file.arrayBuffer().then(function (buf) {
            var text = M.decodeImport(buf);
            var tooLong = M.importTextRefusal(file.name, text);
            if (tooLong) { P.importError = tooLong; P.render(); P.reveal('[data-mkp-import-error]'); return false; }
            var old = re ? mineOf(P, re) : null;
            var req = re ? M.call('/api/prompts/' + M.enc(re), 'POST', { prompt: { text: text, source_name: file.name } })
                : M.call('/api/prompts', 'POST', { prompt: { text: text, source_name: file.name, name: M.baseName(file.name) } });
            return req.then(function (res) {
                if (!res.ok) {
                    P.importError = res.error || file.name + ' could not be saved just now, so nothing changed. Try again.';
                    P.render();
                    return false;
                }
                return P.reloadPrompts().then(function () {
                    if (re) {
                        P.toast('Re-imported ' + file.name + ' at ' + M.clock() + ': the saved copy was replaced.', old ? function () {
                            return M.call('/api/prompts/' + M.enc(re), 'POST', { prompt: { text: old.text,
                                source_name: old.source_name || '' } }).then(function (u) { return reread(P, u); });
                        } : null);
                    } else {
                        var added = res.data.prompt || {};
                        P.toast('Added ' + file.name + ': saved in HyperRelay, so moving or deleting the file changes nothing here.',
                            function () {
                                return M.call('/api/prompts/' + M.enc(added.id), 'DELETE').then(function (u) { return reread(P, u); });
                            });
                    }
                    return true;
                });
            });
        }, function () {
            P.importError = file.name + ' could not be read, so nothing was saved. Pick it again.';
            P.render();
            return false;
        });
    }

    window.MakeupPrompts = { render: render, onFile: onFile, notPicked: notPicked };
})();
