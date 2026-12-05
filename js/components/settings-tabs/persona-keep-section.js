/**
 * persona b2 cont -- Settings > Agent identity > Where your personas live >
 * "Keep this persona with <project>".
 *
 * A persona lives in the person's own folder and works in every project. Kept with the
 * open project, on purpose, its folder (soul, dreams, diary) moves into the project's
 * .hyperrelay-shared/personas/, so it goes wherever the project goes. Two steps: pick
 * and press "Keep this persona with <project>", read the warning (its diary goes with
 * the project's git; a project with no git: not versioned), then "Keep it there".
 * Every keep shows its words with Undo; every kept persona has "Move it back to your
 * HyperRelay folder". No project open: the choice is not offered.
 *
 * Writes POST /api/persona/personas/<id>/keep and /unkeep (keep.py); the page around it
 * is persona-places-section.js (st, paint).
 * Guide: docs/Master-Project-Guide/rebuild/frontend/persona-places.md
 */
(function () {
    'use strict';

    function P() { return window.PersonaPlaces; }
    function h(tag, attrs, kids) { return P().h(tag, attrs, kids); }
    function btn(text, attrs, fn) { return P().btn(text, attrs, fn); }
    function same(a, b) { return String(a || '').replace(/[\\/]+$/, '').toLowerCase() === String(b || '').replace(/[\\/]+$/, '').toLowerCase(); }
    function base(path) { return String(path || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop(); }

    /* The open project's root: the places' project path less its .hyperrelay-shared */
    function projectRoot(pl) { return String(pl.project || '').replace(/[\\/]\.hyperrelay-shared$/, ''); }

    function warnWords(name, pl) {
        var where = pl.project_name;
        var lead = 'Its soul, dreams and diary move into ' + where + ' (' + pl.project + '). ';
        return lead + (pl.project_git ? 'Its diary goes with ' + where + '\'s git: anyone who gets the project can read it.'
            : where + ' has no git, so its diary is not versioned: it is only in that folder.');
    }

    function render(st, paint) {
        var pl = st.places || {};
        var k = st.keep;
        var box = h('section', { class: 'pl-keep', 'data-pl-keep': '', 'aria-label': 'Keep a persona with a project' });
        if (!pl.project) {
            box.setAttribute('data-pl-keep-none', '');
            box.appendChild(h('small', { class: 'pl-words', text: 'Open a project to keep a persona with it. Your personas '
                + 'live in your HyperRelay folder and work in every project.' }));
            return box;
        }
        var where = pl.project_name;
        var root = projectRoot(pl);
        box.appendChild(h('div', { class: 'pl-head' }, [h('b', { text: 'Keep a persona with ' + where })]));
        box.appendChild(h('small', { class: 'pl-words', text: 'A persona lives in your HyperRelay folder and works in every '
            + 'project. Kept with ' + where + ', its folder moves into the project, so it goes wherever the project goes.' }));
        var kept = st.personas.filter(function (p) { return p.kept_with; });
        kept.forEach(function (p) { box.appendChild(keptRow(st, paint, p, root)); });
        var free = st.personas.filter(function (p) { return !p.kept_with; });
        if (pl.project_blocked) {
            box.appendChild(h('p', { class: 'pl-warn', role: 'alert', 'data-pl-keep-blocked': '',
                text: where + ' has a file named .hyperrelay-shared where the folder belongs, so no persona can be kept '
                    + 'with it. Rename or remove that file, then come back.' }));
        } else if (!free.length) {
            box.appendChild(h('small', { class: 'pl-words', 'data-pl-keep-empty': '',
                text: kept.length ? 'Every persona you have is kept with a project.' : 'You have no personas yet. Make one in the chat\'s Persona panel.' }));
        } else {
            if (!free.some(function (p) { return p.id === k.pick; })) k.pick = free[0].id;
            var pick = h('select', { class: 'pl-in', 'data-pl-keep-pick': '', 'aria-label': 'The persona to keep with ' + where },
                free.map(function (p) { return h('option', { value: p.id, text: p.name }); }));
            pick.value = k.pick;
            pick.addEventListener('change', function () { k.pick = pick.value; k.asking = false; k.error = ''; paint(); });
            var chosen = free.filter(function (p) { return p.id === k.pick; })[0];
            box.appendChild(h('div', { class: 'pl-acts' }, [pick,
                btn('Keep this persona with ' + where, { 'data-pl-keep-start': '', 'aria-expanded': k.asking ? 'true' : 'false' },
                    function () { k.asking = true; k.error = ''; k.done = null; paint(); var y = document.querySelector('[data-pl-keep-yes]'); if (y) y.focus(); })]));
            if (k.asking && chosen) {
                box.appendChild(h('div', { class: 'pl-warn', role: 'alert', 'data-pl-keep-warn': '' }, [
                    h('span', { text: warnWords(chosen.name, pl) }),
                    h('span', { class: 'pl-acts' }, [
                        btn('Keep it there', { class: 'pl-btn pl-yes', 'data-pl-keep-yes': '' }, function (e) { keep(st, paint, chosen, e.currentTarget); }),
                        btn('Cancel', { 'data-pl-keep-cancel': '' }, function () { k.asking = false; paint(); })])]));
            }
        }
        if (k.error) box.appendChild(h('p', { class: 'pl-error', role: 'alert', 'data-pl-keep-error': '', text: k.error }));
        if (k.done) {
            box.appendChild(h('p', { class: 'pl-done', role: 'status', 'data-pl-keep-done': '' }, [
                h('span', { text: k.done.words + ' ' }),
                k.done.undo ? btn('Undo', { 'data-pl-keep-undo': '' }, function (e) { unkeep(st, paint, k.done.id, e.currentTarget); }) : null]));
        }
        return box;
    }

    function keptRow(st, paint, p, root) {
        var here = same(p.kept_with, root);
        return h('div', { class: 'pl-row', 'data-pl-kept': p.id }, [
            h('div', { class: 'pl-head' }, [h('b', { text: p.name }),
                here ? h('span', { class: 'pl-badge', 'data-pl-badge': 'project', text: 'This project' })
                    : h('span', { class: 'pl-badge', text: 'Kept with ' + base(p.kept_with) })]),
            h('small', { class: 'pl-words', text: here ? 'Kept with this project: its folder is in the project and goes with it.'
                : 'Kept with ' + base(p.kept_with) + ': it works here too, read from that project\'s folder.' }),
            h('code', { class: 'pl-path', title: p.folder, text: p.folder }),
            h('div', { class: 'pl-acts' }, [btn('Move it back to your HyperRelay folder', { 'data-pl-unkeep': p.id },
                function (e) { unkeep(st, paint, p.id, e.currentTarget); })])]);
    }

    function keep(st, paint, p, b) {
        var k = st.keep;
        b.disabled = true;
        return P().call('/api/persona/personas/' + encodeURIComponent(p.id) + '/keep', 'POST', {}).then(function (r) {
            b.disabled = false;
            k.asking = false;
            if (!r.ok) { k.error = r.error || (p.name + ' could not be kept with the project just now. Nothing was moved.'); paint(); return false; }
            k.error = '';
            k.done = { id: p.id, words: r.data.words, undo: true };
            document.dispatchEvent(new CustomEvent('hr:personaChanged', { detail: { persona: p.id } }));
            return st.reload().then(function () { return true; });
        });
    }

    function unkeep(st, paint, id, b) {
        var k = st.keep;
        b.disabled = true;
        return P().call('/api/persona/personas/' + encodeURIComponent(id) + '/unkeep', 'POST', {}).then(function (r) {
            b.disabled = false;
            if (!r.ok) { k.error = r.error || 'It could not be moved back just now. Nothing was changed.'; paint(); return false; }
            k.error = '';
            k.done = { id: id, words: r.data.words, undo: false };
            document.dispatchEvent(new CustomEvent('hr:personaChanged', { detail: { persona: id } }));
            return st.reload().then(function () { return true; });
        });
    }

    window.PersonaKeep = { render: render, warnWords: warnWords };
})();
