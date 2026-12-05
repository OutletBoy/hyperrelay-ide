/*
 * chat-effort-menu.js -- Per-chat reasoning effort menu beside #chat-model-selector
 * (modeldefaults part b2, E2 + E4 helpers).
 *
 * Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
 *
 * Allow-list rule: queries /api/engine-rebuild/agent-capabilities/{agentId}
 * (or .../preview?provider=&model= when the chat overrides the seat's model)
 * and renders ONLY the levels the resolved model genuinely offers. Hides the
 * menu when capability is absent, malformed, loading, failed, has <= 1 level,
 * or for claude_code seats (which do not read effort_level on /api/engine-rebuild/chat).
 *
 * Classic script; loads right after js/components/chat-model-menu.js in index.html.
 */
(function () {
    'use strict';

    var NO_AGENT_SENTINEL = '__none__';
    var DEFAULT_SENTINEL = '__default__';
    var ALLOWED_WORDS = {
        none: true,
        minimal: true,
        low: true,
        medium: true,
        high: true,
        xhigh: true,
        max: true
    };
    var LEGACY_TIERS = ['low', 'medium', 'high', 'max'];

    var refreshGen = 0;
    var activeState = { agentId: '', model: '', levels: [], defaultLevel: '' };
    var droppedOnce = {};

    function currentChatId() {
        return window.currentChat || 'default.json';
    }

    function findAgent(agentId) {
        if (!agentId) return null;
        var list = Array.isArray(window._cachedAgents) ? window._cachedAgents : [];
        for (var i = 0; i < list.length; i++) {
            if (list[i] && list[i].id === agentId) return list[i];
        }
        return null;
    }

    function savedModelOf(agent) {
        if (window.ChatModelMenu && typeof window.ChatModelMenu.savedModelOf === 'function') {
            return window.ChatModelMenu.savedModelOf(agent);
        }
        return (agent && agent.model) || '';
    }

    function seatEffortOf(agent) {
        if (window.ChatModelMenu && typeof window.ChatModelMenu.effortOf === 'function') {
            return window.ChatModelMenu.effortOf(agent);
        }
        var p = agent && agent.parameters;
        var raw = p && (p.reasoning_effort || p.thinking_level);
        return typeof raw === 'string' ? raw.trim().toLowerCase() : '';
    }

    function showEl(node, on) {
        if (!node) return;
        node.hidden = !on;
        if (on) node.removeAttribute('hidden');
        else node.setAttribute('hidden', 'true');
    }

    function resolveOfferedLevels(capability) {
        if (!capability || typeof capability !== 'object' || !capability.supports_reasoning_effort) {
            return [];
        }
        if (Object.prototype.hasOwnProperty.call(capability, 'effort_levels')) {
            if (!Array.isArray(capability.effort_levels)) return [];
            var clean = [];
            for (var i = 0; i < capability.effort_levels.length; i++) {
                var raw = capability.effort_levels[i];
                if (typeof raw !== 'string') return [];
                var word = raw.trim().toLowerCase();
                if (!word || !ALLOWED_WORDS[word]) return [];
                if (clean.indexOf(word) === -1) clean.push(word);
            }
            if (clean.length === 0 || (clean.length === 1 && clean[0] === 'none')) return [];
            return clean;
        }
        return capability.is_max_effort_capable ? LEGACY_TIERS.slice() : ['low', 'medium', 'high'];
    }

    function resolveDefaultLevel(levels, agent, capDefault) {
        if (!Array.isArray(levels) || levels.length === 0) return '';
        var seatEff = seatEffortOf(agent).toLowerCase();
        if (seatEff && levels.indexOf(seatEff) !== -1) return seatEff;
        var stated = typeof capDefault === 'string' ? capDefault.trim().toLowerCase() : '';
        if (stated && levels.indexOf(stated) !== -1) return stated;
        if (levels.indexOf('medium') !== -1) return 'medium';
        if (levels.indexOf('high') !== -1) return 'high';
        return levels[levels.length - 1];
    }

    async function fetchCapabilitiesFor(agent, resolvedModel) {
        if (!agent || !agent.id) return { ok: false, levels: [], defaultLevel: '' };
        if (agent.provider === 'claude_code') {
            return { ok: true, levels: [], defaultLevel: seatEffortOf(agent), claudeCode: true };
        }
        var baseModel = savedModelOf(agent);
        var model = resolvedModel || baseModel;
        var url = (model && model !== baseModel && agent.provider)
            ? ('/api/engine-rebuild/agent-capabilities/preview?provider='
                + encodeURIComponent(agent.provider) + '&model=' + encodeURIComponent(model))
            : ('/api/engine-rebuild/agent-capabilities/' + encodeURIComponent(agent.id));
        try {
            var res = await fetch(url);
            if (!res || !res.ok) return { ok: false, levels: [], defaultLevel: '' };
            var cap = await res.json();
            var levels = resolveOfferedLevels(cap);
            var defLvl = resolveDefaultLevel(levels, agent, cap && cap.effort_default);
            return { ok: true, levels: levels, defaultLevel: defLvl, capability: cap };
        } catch (_) {
            return { ok: false, levels: [], defaultLevel: '' };
        }
    }

    function ensureSelect() {
        var existing = document.querySelector('[data-chat-effort-select]');
        if (existing) return existing;
        var modelSel = document.getElementById('chat-model-selector');
        if (!modelSel || !modelSel.parentNode) return null;
        var sel = document.createElement('select');
        sel.id = 'chat-effort-selector';
        sel.className = 'composer-select composer-select-effort';
        sel.setAttribute('data-chat-effort-select', '1');
        sel.setAttribute('aria-label', 'Effort for this chat');
        sel.setAttribute('title', 'Switch the reasoning effort for this chat');
        showEl(sel, false);

        sel.addEventListener('change', function () {
            var aid = window.activeAgentId;
            if (!aid || aid === NO_AGENT_SENTINEL) return;
            var chat = currentChatId();
            var chosen = sel.value;
            var defLvl = activeState.agentId === aid ? activeState.defaultLevel : '';
            var override = (chosen && chosen !== DEFAULT_SENTINEL && chosen !== defLvl) ? chosen : '';
            if (typeof window.setChatActiveEffort === 'function') {
                window.setChatActiveEffort(chat, aid, override);
            }
            if (typeof window._reflectChatModelForActiveAgent === 'function') {
                window._reflectChatModelForActiveAgent();
            }
        });

        if (modelSel.nextSibling) modelSel.parentNode.insertBefore(sel, modelSel.nextSibling);
        else modelSel.parentNode.appendChild(sel);
        return sel;
    }

    function notifyOnce(key, text) {
        if (droppedOnce[key]) return;
        droppedOnce[key] = true;
        if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
            document.dispatchEvent(new CustomEvent('hyperrelay:chat-model-choice-notice', {
                detail: { kind: 'info', text: text }
            }));
        }
    }

    function paintSelect(sel, levels, defLvl, overrideEff) {
        if (!sel) return;
        if (!Array.isArray(levels) || levels.length <= 1) {
            sel.innerHTML = '';
            showEl(sel, false);
            return;
        }
        sel.innerHTML = '';
        var defOpt = document.createElement('option');
        defOpt.value = DEFAULT_SENTINEL;
        defOpt.textContent = 'Default -- ' + (defLvl || levels[0]);
        sel.appendChild(defOpt);
        for (var i = 0; i < levels.length; i++) {
            var o = document.createElement('option');
            o.value = levels[i];
            o.textContent = levels[i];
            sel.appendChild(o);
        }
        sel.value = (overrideEff && overrideEff !== defLvl && levels.indexOf(overrideEff) !== -1)
            ? overrideEff : DEFAULT_SENTINEL;
        showEl(sel, true);
    }

    function syncFromStore() {
        var sel = ensureSelect();
        if (!sel) return;
        var aid = window.activeAgentId;
        if (!aid || aid === NO_AGENT_SENTINEL || activeState.agentId !== aid) {
            showEl(sel, false);
            return;
        }
        var ov = (typeof window.getChatActiveEffort === 'function')
            ? window.getChatActiveEffort(currentChatId(), aid) : undefined;
        paintSelect(sel, activeState.levels, activeState.defaultLevel, ov);
    }

    async function refresh(agentId) {
        var aid = agentId || window.activeAgentId;
        var sel = ensureSelect();
        var gen = ++refreshGen;
        if (!aid || aid === NO_AGENT_SENTINEL) {
            activeState = { agentId: '', model: '', levels: [], defaultLevel: '' };
            if (sel) showEl(sel, false);
            return;
        }
        var agent = findAgent(aid);
        var chat = currentChatId();
        var modelOv = (typeof window.getChatActiveModel === 'function')
            ? window.getChatActiveModel(chat, aid) : '';
        var resolvedModel = modelOv || savedModelOf(agent);

        if (!agent || agent.provider === 'claude_code') {
            activeState = { agentId: aid, model: resolvedModel, levels: [], defaultLevel: seatEffortOf(agent) };
            if (window.ChatModelChoice && window.ChatModelChoice.setCapabilityState) {
                window.ChatModelChoice.setCapabilityState(aid, resolvedModel, 'ready', []);
            }
            if (sel) showEl(sel, false);
            return;
        }

        if (sel) showEl(sel, false);
        if (window.ChatModelChoice && window.ChatModelChoice.setCapabilityState) {
            window.ChatModelChoice.setCapabilityState(aid, resolvedModel, 'loading', []);
        }

        var res = await fetchCapabilitiesFor(agent, resolvedModel);
        if (gen !== refreshGen) return;

        if (!res.ok) {
            activeState = { agentId: aid, model: resolvedModel, levels: [], defaultLevel: '' };
            if (window.ChatModelChoice && window.ChatModelChoice.setCapabilityState) {
                window.ChatModelChoice.setCapabilityState(aid, resolvedModel, 'failed', []);
            }
            if (sel) showEl(sel, false);
            return;
        }

        activeState = {
            agentId: aid,
            model: resolvedModel,
            levels: res.levels,
            defaultLevel: res.defaultLevel
        };
        if (window.ChatModelChoice && window.ChatModelChoice.setCapabilityState) {
            window.ChatModelChoice.setCapabilityState(aid, resolvedModel, 'ready', res.levels);
        }

        var savedEff = (typeof window.getChatActiveEffort === 'function')
            ? window.getChatActiveEffort(chat, aid) : undefined;
        if (savedEff && res.levels.indexOf(savedEff) === -1) {
            if (typeof window.setChatActiveEffort === 'function') {
                window.setChatActiveEffort(chat, aid, '');
            }
            notifyOnce(
                chat + '|' + aid + '|' + resolvedModel + '|' + savedEff,
                (resolvedModel || 'This model') + ' does not offer ' + savedEff + '; using its default.'
            );
            savedEff = '';
        }

        paintSelect(sel, res.levels, res.defaultLevel, savedEff);
        if (typeof window._reflectChatModelForActiveAgent === 'function') {
            window._reflectChatModelForActiveAgent();
        }
    }

    function buildSavePreview(oldModel, newModel, oldEffort, newEffort) {
        var parts = [];
        if (newModel && newModel !== oldModel) {
            parts.push('Model: ' + (oldModel || 'default') + ' -> ' + newModel);
        }
        if (newEffort && newEffort !== oldEffort) {
            parts.push('Effort: ' + (oldEffort || 'default') + ' -> ' + newEffort);
        }
        return parts.join(' | ');
    }

    async function validateEffortForSave(agent, targetModel, newEffort) {
        if (!newEffort) return { ok: true };
        if (agent && agent.provider === 'claude_code') {
            return { ok: false, error: 'Claude Code effort is set via /effort in chat; nothing saved.' };
        }
        var res = await fetchCapabilitiesFor(agent, targetModel);
        if (!res.ok || res.levels.indexOf(newEffort) === -1) {
            return {
                ok: false,
                error: (targetModel || 'This model') + ' does not offer ' + newEffort + '; nothing saved.'
            };
        }
        return { ok: true };
    }

    function boot() {
        ensureSelect();
        window.addEventListener('activeAgentChanged', function () { refresh(window.activeAgentId); });
        document.addEventListener('hyperrelay:roster-updated', function () { refresh(window.activeAgentId); });
        document.addEventListener('hyperrelay:chat-model-choice-loaded', function () { refresh(window.activeAgentId); });
        document.addEventListener('hyperrelay:chat-model-choice-changed', function (ev) {
            var d = (ev && ev.detail) || {};
            if (d.agentId && d.agentId !== window.activeAgentId) return;
            if ('modelId' in d) {
                refresh(window.activeAgentId);
            } else {
                syncFromStore();
            }
        });
        if (window.activeAgentId && window.activeAgentId !== NO_AGENT_SENTINEL) {
            refresh(window.activeAgentId);
        }
    }

    window.ChatEffortMenu = {
        resolveOfferedLevels: resolveOfferedLevels,
        resolveDefaultLevel: resolveDefaultLevel,
        fetchCapabilitiesFor: fetchCapabilitiesFor,
        refresh: refresh,
        syncFromStore: syncFromStore,
        buildSavePreview: buildSavePreview,
        validateEffortForSave: validateEffortForSave,
        getOfferedLevels: function (aid) {
            return (!aid || activeState.agentId === aid) ? activeState.levels.slice() : [];
        },
        defaultLevelFor: function (aid) {
            return (!aid || activeState.agentId === aid) ? activeState.defaultLevel : '';
        }
    };

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', boot);
        } else {
            boot();
        }
    }
})();
