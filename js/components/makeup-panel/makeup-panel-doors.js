/**
 * aimakeup b2 -- the make-up panel's doors. The same component opens from:
 *   the chat's chip   (#makeup-chip beside the chat's model; a popover; scope: this
 *                      chat or the profile, the person's pick; the dot while the
 *                      chat differs from its profile)
 *   the phone sheet   (the Model sheet; a one-open accordion, Model | Persona)
 *   Settings          (Your models > Edit; tabs Model | Persona; the profile)
 *   a loop seat       (MakeupPanel.open({door: 'seat'}); the seat's override)
 * The door only picks the scope. Closing with unsaved words asks first, and keeps
 * the words whatever the answer.
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
(function () {
    'use strict';
    var M = window.MakeupModel;
    var L = window.MakeupLayers;
    var MP = window.MakeupPanel;
    var h = L.h;
    var current = null;       // {P, kind: 'popover' | 'phone' | 'settings', ...}
    var releasing = false;    // a close the person already answered: let it through
    var chipGen = 0;

    function activeAgent() {
        var id = window.activeAgentId;
        if (!id) {
            var sel = document.getElementById('target-selector');
            id = sel ? sel.value : '';
        }
        return id && id !== '__none__' ? String(id) : '';
    }
    function currentChat() { return typeof window.currentChat === 'string' ? window.currentChat : ''; }
    function live(c) { return !!c && document.contains(c.P.root); }

    /* ---- the chip and its dot */
    function refreshChip() {
        var chip = document.getElementById('makeup-chip');
        if (!chip) return;
        var id = activeAgent();
        var dot = chip.querySelector('[data-mkp-dot]');
        chip.hidden = !id;
        var gen = ++chipGen;
        var chat = currentChat();
        if (!id || !chat) { if (dot) dot.hidden = true; return; }
        M.call('/api/makeup/' + M.enc(id) + '/effective?chat=' + M.enc(chat)).then(function (r) {
            if (gen !== chipGen) return;
            var differs = !!(r.ok && r.data.differs);
            if (dot) dot.hidden = !differs;
            chip.setAttribute('aria-label', differs ? 'Persona: this chat has its own changes' : 'Persona: the AI\'s persona and make-up');
            chip.title = differs ? 'This chat has its own changes to the AI\'s persona' : 'The AI\'s persona: its soul, dreams, personality, role, base instructions and diary';
        });
    }

    /* ---- the popover (the chip's door and the seat's) */
    function open(o) {
        o = o || {};
        closeNow();
        var agentId = o.agentId || activeAgent();
        if (!agentId) return null;
        var door = o.door === 'seat' ? 'seat' : 'chat';
        /* the head never scrolls away, so it repeats which scope is edited */
        var where = h('small', { class: 'mkp-pop-scope', 'data-mkp-head-scope': '' });
        var P = MP.create({ door: door, agentId: agentId, chat: o.chat !== undefined ? o.chat : currentChat(),
            onTab: function (p) {
                where.textContent = p.gone ? '' : p.scope === 'chat' ? 'Editing this chat only'
                    : p.scope === 'seat' ? 'Editing this seat only' : 'Editing ' + p.name + '\'s defaults';
            } });
        var title = h('b', { class: 'mkp-pop-title', text: 'Model and persona' });
        var x = h('button', { type: 'button', class: 'mkp-x', 'data-mkp-close': '', 'aria-label': 'Close', text: '\u00D7',
            on: { click: function () { requestClose(); } } });
        var pop = h('div', { id: 'makeup-popover', class: 'mkp-pop', role: 'dialog', 'aria-label': 'Model and persona' },
            [h('div', { class: 'mkp-pop-head' }, [h('span', { class: 'mkp-pop-names' }, [title, where]), x]), P.root]);
        document.body.appendChild(pop);
        if (window.LlmControlsSection && typeof window.LlmControlsSection.mount === 'function') {
            window.LlmControlsSection.mount(P.modelRows, { role: false });   // persona b2: Role is in Persona
        }
        current = { P: P, kind: 'popover', pop: pop };
        place(pop);
        var chip = document.getElementById('makeup-chip');
        if (chip) chip.setAttribute('aria-expanded', 'true');
        P.load().then(function () {
            title.textContent = P.name + ': model and persona';
            pop.setAttribute('aria-label', title.textContent);
            var first = P.root.querySelector('[aria-selected="true"]');
            if (first && current && current.P === P) first.focus({ preventScroll: true });
        });
        return P;
    }
    function place(pop) {
        var chip = document.getElementById('makeup-chip');
        var r = chip && !chip.hidden ? chip.getBoundingClientRect() : null;
        var w = Math.min(460, window.innerWidth - 24);
        pop.style.width = w + 'px';
        if (!r || !r.width) {
            pop.style.left = Math.max(12, (window.innerWidth - w) / 2) + 'px';
            pop.style.top = '64px';
            pop.style.maxHeight = (window.innerHeight - 88) + 'px';
            return;
        }
        pop.style.left = Math.max(12, Math.min(r.left, window.innerWidth - w - 12)) + 'px';
        var above = r.top - 16;
        var below = window.innerHeight - r.bottom - 16;
        if (above >= below) {
            pop.style.bottom = (window.innerHeight - r.top + 8) + 'px';
            pop.style.maxHeight = Math.min(above, 680) + 'px';
        } else {
            pop.style.top = (r.bottom + 8) + 'px';
            pop.style.maxHeight = Math.min(below, 680) + 'px';
        }
    }

    /* ---- closing: the instant close keeps drafts; requestClose asks first */
    function closeNow() {
        var c = current;
        current = null;
        if (!c) return;
        if (c.kind === 'popover') {
            if (c.pop.parentNode) c.pop.parentNode.removeChild(c.pop);
            var chip = document.getElementById('makeup-chip');
            if (chip) {
                chip.setAttribute('aria-expanded', 'false');
                if (c.pop.contains(document.activeElement) || document.activeElement === document.body) chip.focus({ preventScroll: true });
            }
        } else if (c.kind === 'phone') {
            if (live(c) && window.PhoneShell && typeof window.PhoneShell.closeSheet === 'function') window.PhoneShell.closeSheet();
        } else if (c.kind === 'settings') {
            releasing = true;
            try { if (c.dialog.open) c.dialog.close(); } finally { releasing = false; }
        }
    }
    function requestClose() {
        if (!current) return true;
        return current.P.whenSaved('close', closeNow);
    }
    /* The phone sheet's own ways out ask here first (phone-sheet-controls.js). */
    function holdSheetClose(close) {
        var c = current;
        if (releasing || !c || c.kind !== 'phone' || !live(c) || !c.P.dirtyKeys().length) return false;
        c.P.whenSaved('close', function () {
            releasing = true;
            try { close(); } finally { releasing = false; }
        });
        return true;
    }

    /* ---- the phone's Model sheet */
    function mountPhone(body) {
        var id = activeAgent();
        if (!body || !id) return null;
        var keepTab = current && current.kind === 'phone' && current.P.agentId !== id ? current.P.tab : 'model';
        var P = MP.create({ door: 'phone', agentId: id, chat: currentChat(), onTab: phoneTab });
        P.tab = keepTab;
        var llm = body.querySelector('#hr-sheet-llm');
        body.insertBefore(P.root, llm || body.firstChild);
        body.appendChild(P.lower);
        current = { P: P, kind: 'phone', body: body };
        P.load();
        return P;
    }
    function phoneTab(P) {
        var body = current && current.P === P ? current.body : null;
        if (!body) return;
        if (P.tab === 'who') body.setAttribute('data-mkp-who-open', '');
        else body.removeAttribute('data-mkp-who-open');
        var words = P.tab === 'who' ? (P.open ? 'Persona: ' + L.LABELS[P.open] : 'Persona') : 'Model';
        var title = document.getElementById('hr-sheet-title');
        if (title && document.body.getAttribute('data-sheet') === 'model') title.textContent = words;
        ['hr-sheet-handle', 'hr-sheet-close'].forEach(function (nid) {
            var n = document.getElementById(nid);
            if (n) n.setAttribute('aria-label', 'Close ' + words);
        });
    }

    /* ---- Settings > Your models > Edit: tabs Model | Persona, the profile's scope */
    function attachSettings(o) {
        var P = MP.create({ door: 'settings', agentId: o.agent.id, chat: '', modelPane: o.body, agent: o.agent,
            onTab: function (p) {
                o.foot.hidden = p.tab !== 'model';
                if (o.save) o.save.hidden = p.tab !== 'model';
            } });
        o.form.insertBefore(P.root, o.foot);
        var knobs = o.body.querySelector('[data-card-knobs]');
        var legacy = o.agent.parameters && typeof o.agent.parameters.system_prompt_override === 'string'
            && o.agent.parameters.system_prompt_override.trim();
        var moved = h('p', { class: 'hr-roster-edit-line', 'data-mkp-moved': '' }, [
            'Custom instructions moved: they are the Base instructions now, under ',
            h('button', { type: 'button', class: 'mkp-link', text: 'Persona', on: { click: function () { P.setTab('who'); } } }),
            legacy ? '. The instructions you saved still run, under HyperRelay\'s prompt.' : '.']);
        if (knobs) o.body.insertBefore(moved, knobs.previousSibling && knobs.previousSibling.hasAttribute
            && knobs.previousSibling.hasAttribute('data-defaults-line') ? knobs.previousSibling : knobs);
        else o.body.appendChild(moved);
        function hold() {
            if (releasing || !P.ready || !P.dirtyKeys().length) return false;
            P.whenSaved('close', function () {
                releasing = true;
                try { if (o.dialog.open) o.dialog.close(); } finally { releasing = false; }
            });
            return true;
        }
        o.dialog.__mkpHold = hold;
        o.dialog.__mkp = P;
        o.dialog.addEventListener('cancel', function (e) { if (hold()) e.preventDefault(); });
        o.dialog.addEventListener('close', function () { if (current && current.P === P) current = null; });
        return {
            opened: function () {
                P.tab = 'model';
                P.open = null;
                P.ready = false;
                current = { P: P, kind: 'settings', dialog: o.dialog };
                P.load();
            }
        };
    }
    function openSettingsDoor(agentId, tab) {
        var tries = 0;
        function go() {
            var card = document.querySelector('[data-roster-card="' + agentId + '"]');
            var edit = card ? card.querySelector('[data-card-edit]') : null;
            if (!edit) {
                if (++tries < 300) setTimeout(go, 50);   // the roster is read first: up to 15 s
                return;
            }
            edit.click();
            var dlg = document.querySelector('[data-card-edit-view="' + agentId + '"]');
            if (dlg && dlg.__mkp && tab) {
                var P = dlg.__mkp;
                var waits = 0;
                var wait = function () {
                    // Settings re-mounted its roster meanwhile: this dialog went with it; find the new card
                    if (!dlg.isConnected) { if (++tries < 300) setTimeout(go, 50); return; }
                    if (P.ready) P.setTab(tab); else if (++waits < 300) setTimeout(wait, 50);
                };
                wait();
            }
        }
        // the roster on screen (its cards may still be loading) is not opened again: a second
        // open would re-mount it under the dialog this door is opening. Opened here, the card
        // is sought once the open has mounted, never in the copy it replaces.
        var shell = document.getElementById('settings-modal');
        var shown = shell && !shell.classList.contains('hidden') && document.querySelector('[data-roster]');
        if (!shown && window.settingsModal) {
            Promise.resolve(window.settingsModal.open({ section: 'model-providers' })).then(go, go);
        } else {
            go();
        }
    }

    /* ---- wiring */
    function install() {
        var chip = document.getElementById('makeup-chip');
        if (chip && !chip.__mkp) {
            chip.__mkp = true;
            chip.addEventListener('click', function () {
                if (current && current.kind === 'popover') requestClose();
                else open({ door: 'chat' });
            });
        }
        var sel = document.getElementById('target-selector');
        if (sel) sel.addEventListener('change', refreshChip);
        refreshChip();
        setTimeout(refreshChip, 1500);   // the boot's own restore of the picked model
    }
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && current && current.kind === 'popover') { e.stopPropagation(); requestClose(); }
    }, true);
    document.addEventListener('mousedown', function (e) {
        if (!current || current.kind !== 'popover') return;
        var chip = document.getElementById('makeup-chip');
        if (current.pop.contains(e.target) || (chip && chip.contains(e.target))) return;
        requestClose();
    }, true);
    window.addEventListener('activeAgentChanged', function () {
        refreshChip();
        if (current && current.kind === 'popover' && current.P.agentId !== activeAgent()) requestClose();
        if (current && current.kind === 'phone' && live(current) && current.P.agentId !== activeAgent()) {
            var c = current;
            c.P.root.remove();
            c.P.lower.remove();
            mountPhone(c.body);
        }
    });
    document.addEventListener('hyperrelay:chat-changed', function () {
        refreshChip();
        if (current && current.kind === 'popover' && current.P.chat !== currentChat()) requestClose();
    });
    window.addEventListener('resize', function () {
        if (current && current.kind === 'popover') place(current.pop);
        var a = document.activeElement;
        if (current && a && a.matches && a.matches('[data-mkp-text]')) current.P.keepInView(a);
    });
    if (window.visualViewport) {
        window.visualViewport.addEventListener('resize', function () {
            var a = document.activeElement;
            if (current && a && a.matches && a.matches('[data-mkp-text]')) current.P.keepInView(a);
        });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install);
    else install();

    Object.assign(MP, {
        open: open, close: closeNow, requestClose: requestClose, refreshChip: refreshChip, mountPhone: mountPhone,
        attachSettings: attachSettings, openSettingsDoor: openSettingsDoor, holdSheetClose: holdSheetClose,
        current: function () { return current ? current.P : null; }
    });
})();
