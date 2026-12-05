/*
 * phone-effort-row.js -- Per-chat reasoning effort row inside #hr-model-sheet
 * (modeldefaults part b2, E2 at 390 px).
 *
 * Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
 *
 * Reads the same ChatModelChoice store and ChatEffortMenu capability allow-list
 * as the desktop effort menu. Shown only when the resolved model offers >1
 * effort level and the seat is not claude_code. Full-width 44 px touch target
 * that fits within 390 px with nothing clipped.
 *
 * Classic script; loads right before js/components/phone-model-sheet.js in index.html.
 */
(function () {
    'use strict';

    var DEFAULT_SENTINEL = '__default__';

    function currentChatId() {
        return window.currentChat || 'default.json';
    }

    function currentEffort(agentId) {
        if (typeof window.getChatActiveEffort === 'function') {
            return window.getChatActiveEffort(currentChatId(), agentId);
        }
        return undefined;
    }

    function currentModel(agent) {
        var ov = (typeof window.getChatActiveModel === 'function')
            ? window.getChatActiveModel(currentChatId(), agent.id) : '';
        if (ov) return ov;
        if (window.ChatModelMenu && typeof window.ChatModelMenu.savedModelOf === 'function') {
            return window.ChatModelMenu.savedModelOf(agent);
        }
        return (agent && agent.model) || '';
    }

    function mount(container, agent, onStateChange) {
        if (!container || !agent) return null;
        var row = document.createElement('div');
        row.className = 'hr-phone-effort-row';
        row.setAttribute('data-phone-effort-row', '1');
        row.style.marginTop = '8px';
        row.style.width = '100%';
        row.style.boxSizing = 'border-box';
        row.hidden = true;

        var label = document.createElement('span');
        label.className = 'hr-model-row-title';
        label.textContent = 'Effort for this chat';
        label.style.display = 'block';
        label.style.margin = '0 0 4px 0';
        row.appendChild(label);

        var sel = document.createElement('select');
        sel.className = 'hr-phone-effort-select';
        sel.setAttribute('data-phone-effort-select', '1');
        sel.setAttribute('aria-label', 'Effort for this chat');
        sel.style.width = '100%';
        sel.style.minHeight = '44px';
        sel.style.boxSizing = 'border-box';
        sel.style.padding = '8px 10px';
        sel.style.borderRadius = '8px';
        sel.style.background = 'var(--hr-surface-2,#27272a)';
        sel.style.color = 'inherit';
        sel.style.border = '1px solid var(--hr-border,#3f3f46)';
        row.appendChild(sel);

        container.appendChild(row);

        var state = { levels: [], defaultLevel: '', gen: 0 };

        function sync() {
            if (!row.isConnected) return;
            if (!state.levels || state.levels.length <= 1 || agent.provider === 'claude_code') {
                row.hidden = true;
                return;
            }
            var ov = currentEffort(agent.id);
            sel.value = (ov && ov !== state.defaultLevel && state.levels.indexOf(ov) !== -1)
                ? ov : DEFAULT_SENTINEL;
            row.hidden = false;
        }

        function paint(levels, defLvl) {
            state.levels = Array.isArray(levels) ? levels.slice() : [];
            state.defaultLevel = defLvl || '';
            sel.innerHTML = '';
            if (state.levels.length <= 1 || agent.provider === 'claude_code') {
                row.hidden = true;
                return;
            }
            var defOpt = document.createElement('option');
            defOpt.value = DEFAULT_SENTINEL;
            defOpt.textContent = 'Default -- ' + (state.defaultLevel || state.levels[0]);
            sel.appendChild(defOpt);
            for (var i = 0; i < state.levels.length; i++) {
                var o = document.createElement('option');
                o.value = state.levels[i];
                o.textContent = state.levels[i];
                sel.appendChild(o);
            }
            sync();
        }

        function refresh() {
            if (!row.isConnected) return;
            if (agent.provider === 'claude_code') {
                paint([], '');
                return;
            }
            var gen = ++state.gen;
            var model = currentModel(agent);
            var fetcher = window.ChatEffortMenu && window.ChatEffortMenu.fetchCapabilitiesFor;
            if (typeof fetcher !== 'function') {
                paint([], '');
                return;
            }
            fetcher(agent, model).then(function (res) {
                if (gen !== state.gen || !row.isConnected) return;
                if (!res || !res.ok) {
                    paint([], '');
                    return;
                }
                if (window.ChatModelChoice && window.ChatModelChoice.setCapabilityState) {
                    window.ChatModelChoice.setCapabilityState(agent.id, model, 'ready', res.levels);
                }
                paint(res.levels, res.defaultLevel);
                if (typeof onStateChange === 'function') onStateChange();
            }).catch(function () {
                if (gen === state.gen) paint([], '');
            });
        }

        sel.addEventListener('change', function () {
            var chosen = sel.value;
            var ov = (chosen && chosen !== DEFAULT_SENTINEL && chosen !== state.defaultLevel) ? chosen : '';
            if (typeof window.setChatActiveEffort === 'function') {
                window.setChatActiveEffort(currentChatId(), agent.id, ov);
            }
            sync();
            if (typeof onStateChange === 'function') onStateChange();
        });

        refresh();
        return { row: row, select: sel, sync: sync, refresh: refresh };
    }

    window.PhoneEffortRow = { mount: mount };
})();
