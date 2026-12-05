/*
 * phone-model-sheet.js -- the Model sheet body (PF-2).
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-18-pf2-phonelayout-model-the-model-sheet-body.md
 *
 * WHAT THIS IS. When the phone Model sheet opens, this fills #hr-model-sheet
 * inside #hr-sheet-body with the same controls the desktop composer already
 * has: a model picker (the configured roster, grouped by provider), plus
 * effort, thinking level, temperature, and role. Large tap targets. Writes
 * the SAME state those desktop controls write -- setChatActiveModel,
 * /api/agents/manage, updateAgentRole -- never a parallel copy. Fill does
 * not wipe siblings in the host (PF-1 may later put the composer strip
 * there).
 *
 * WHAT THIS IS NOT. It is not a second roster and not a new API. PF-1 may
 * later hide .composer-controls on phone; this sheet still writes the
 * desktop maps either way.
 */

(function () {
    'use strict';

    var SOURCE = 'phone-model-sheet';
    var fillGen = 0;
    var watching = false;
    var syncChatModelUi = null;

    function el(tag, props, kids) {
        var node = document.createElement(tag);
        Object.keys(props || {}).forEach(function (key) {
            if (key === 'class') { node.className = props[key]; return; }
            if (key === 'text') { node.textContent = props[key]; return; }
            node.setAttribute(key, props[key]);
        });
        (kids || []).forEach(function (kid) { if (kid) { node.appendChild(kid); } });
        return node;
    }

    function chatId() {
        return window.currentChat || 'default.json';
    }

    function chatAgents() {
        return (window._cachedAgents || []).filter(function (a) {
            return a && !a.is_summarizer && a.enabled !== false;
        });
    }

    function providerLabel(raw) {
        var key = String(raw || '').toLowerCase();
        var names = {
            anthropic: 'Anthropic', openai: 'OpenAI', google: 'Google',
            vertex: 'Vertex', xai: 'xAI', deepseek: 'DeepSeek',
            claude_code: 'Claude Code'
        };
        return names[key] || (raw || 'Other');
    }

    function currentOverride(agentId) {
        if (typeof window.getChatActiveModel === 'function') {
            return window.getChatActiveModel(chatId(), agentId);
        }
        return undefined;
    }

    function isModelSelected(agent, modelId) {
        if (window.activeAgentId !== agent.id) { return false; }
        var override = currentOverride(agent.id);
        if (override) { return override === modelId; }
        return agent.model === modelId;
    }

    /* -------------------------------------------------------------- writes
     * These are the desktop writers. The sheet is a view over them. */

    function writeModel(agent, modelId) {
        var sel = document.getElementById('target-selector');
        if (sel) { sel.value = agent.id; }
        window.activeAgentId = agent.id;
        if (typeof window.switchTarget === 'function') {
            window.switchTarget(agent.id);
        } else if (typeof window.setActiveAgent === 'function') {
            window.setActiveAgent(agent.id);
        }
        if (typeof window.setChatActiveModel === 'function') {
            window.setChatActiveModel(chatId(), agent.id, modelId);
        }
        var chatSel = document.getElementById('chat-model-selector');
        if (chatSel) { chatSel.value = modelId; }
        paintSelected();
        refillControls(agent);
    }

    function mergeParams(agent, patch) {
        var merged = {};
        var src = agent.parameters || {};
        Object.keys(src).forEach(function (k) { merged[k] = src[k]; });
        Object.keys(patch).forEach(function (k) { merged[k] = patch[k]; });
        agent.parameters = merged;
        return merged;
    }

    function writeParam(agent, patch) {
        // persona d1: in the panel's This chat scope the row saves to this chat, never the profile
        var lcs = window.LlmControlsSection;
        var scoped = lcs && typeof lcs.writeScoped === 'function' ? lcs.writeScoped(agent, patch) : null;
        if (scoped) { return scoped; }
        var merged = mergeParams(agent, patch);
        return fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'update',
                agent_id: agent.id,
                agent: { parameters: merged }
            })
        }).then(function (r) {
            if (r.ok) {
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                    { detail: { agentId: agent.id, source: SOURCE } }));
            }
            return r.ok;
        }).catch(function () { return false; });
    }

    /* -------------------------------------------------------------- paint */

    function chipButton(attr, value, label, selected, onPick) {
        var btn = el('button', {
            type: 'button',
            class: 'hr-model-chip' + (selected ? ' is-selected' : ''),
            'aria-pressed': selected ? 'true' : 'false'
        }, [el('span', { text: label })]);
        btn.setAttribute(attr, value);
        btn.addEventListener('click', function () {
            var row = btn.parentNode;
            if (row) {
                Array.prototype.forEach.call(row.querySelectorAll('.hr-model-chip'), function (n) {
                    n.classList.remove('is-selected');
                    n.setAttribute('aria-pressed', 'false');
                });
            }
            btn.classList.add('is-selected');
            btn.setAttribute('aria-pressed', 'true');
            onPick(value);
        });
        return btn;
    }

    function chipRow(title, attr, values, current, onPick) {
        var row = el('div', { class: 'hr-model-row' }, [
            el('h3', { class: 'hr-model-row-title', text: title })
        ]);
        var chips = el('div', { class: 'hr-model-chips' });
        values.forEach(function (v) {
            chips.appendChild(chipButton(attr, v, String(v), v === current, onPick));
        });
        row.appendChild(chips);
        return row;
    }

    function modelButton(agent, modelId, label) {
        var selected = isModelSelected(agent, modelId);
        var btn = el('button', {
            type: 'button',
            class: 'hr-model-choice' + (selected ? ' is-selected' : ''),
            'data-hr-model': modelId,
            'data-hr-agent': agent.id,
            'aria-pressed': selected ? 'true' : 'false'
        }, [
            el('span', { class: 'hr-model-choice-name', text: label || modelId }),
            el('span', { class: 'hr-model-choice-id', text: modelId })
        ]);
        btn.addEventListener('click', function () { writeModel(agent, modelId); });
        return btn;
    }

    function tempRow(agent, cap) {
        var pin = (window.LlmControlsSection && window.LlmControlsSection.temperatureDisabledReason)
            ? window.LlmControlsSection.temperatureDisabledReason(agent, cap) : '';
        var max = cap.temperature_max;
        var stored = (agent.parameters && typeof agent.parameters.temperature === 'number')
            ? agent.parameters.temperature : 1.0;
        var shown = pin ? 1.0 : stored;
        var row = el('div', { class: 'hr-model-row hr-model-row-temp' }, [
            el('h3', { class: 'hr-model-row-title', text: 'Temperature' })
        ]);
        var wrap = el('div', { class: 'hr-model-temp-wrap' });
        if (pin) { wrap.setAttribute('title', pin); }
        var slider = el('input', {
            class: 'hr-model-temp-slider',
            type: 'range',
            min: '0',
            max: String(max),
            step: '0.1',
            value: String(shown),
            'aria-label': pin ? ('Temperature slider (' + pin + ')') : 'Temperature slider'
        });
        var num = el('input', {
            id: 'hr-model-temp',
            class: 'hr-model-temp-number',
            type: 'number',
            min: '0',
            max: String(max),
            step: '0.1',
            value: String(shown),
            'aria-label': pin ? ('Temperature value (' + pin + ')') : 'Temperature'
        });
        wrap.appendChild(slider);
        wrap.appendChild(num);
        row.appendChild(wrap);
        if (pin) {
            slider.disabled = true;
            num.disabled = true;
            return row;
        }
        var commit = function (raw) {
            var t = parseFloat(raw);
            if (isNaN(t)) { return; }
            t = Math.max(0, Math.min(max, t));
            slider.value = String(t);
            num.value = String(t);
            writeParam(agent, { temperature: t });
        };
        slider.addEventListener('input', function () { num.value = slider.value; });
        num.addEventListener('input', function () {
            var t = Math.max(0, Math.min(max, parseFloat(num.value) || 0));
            slider.value = String(t);
        });
        slider.addEventListener('change', function () { commit(slider.value); });
        num.addEventListener('change', function () { commit(num.value); });
        return row;
    }

    function paintPicker(root, list) {
        var groups = {};
        var order = [];
        list.forEach(function (agent) {
            var key = agent.provider || 'other';
            if (!groups[key]) { groups[key] = []; order.push(key); }
            groups[key].push(agent);
        });
        var picker = el('div', { class: 'hr-model-picker', 'aria-label': 'Models' });
        order.forEach(function (key) {
            var section = el('div', { class: 'hr-model-group', 'data-hr-provider': key });
            section.appendChild(el('h3', {
                class: 'hr-model-group-title',
                text: providerLabel(key)
            }));
            groups[key].forEach(function (agent) {
                section.appendChild(modelButton(agent, agent.model, agent.name || agent.model));
            });
            picker.appendChild(section);
        });
        picker.id = 'hr-model-picker';
        root.appendChild(picker);
    }

    function paintSelected() {
        var root = document.getElementById('hr-model-sheet');
        if (!root) { return; }
        Array.prototype.forEach.call(root.querySelectorAll('[data-hr-model]'), function (btn) {
            var agentId = btn.getAttribute('data-hr-agent');
            var modelId = btn.getAttribute('data-hr-model');
            var agent = null;
            chatAgents().forEach(function (a) { if (a.id === agentId) { agent = a; } });
            var on = !!(agent && isModelSelected(agent, modelId));
            btn.classList.toggle('is-selected', on);
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
    }

    function refillControls(agent) {
        var host = document.getElementById('hr-model-controls');
        if (!host || !agent) { return; }
        var capUrl = '/api/engine-rebuild/agent-capabilities/' + encodeURIComponent(agent.id);
        // persona b2: the Role row moved to the Persona part (the accordion below)
        var lcs = window.LlmControlsSection;   // persona d1: this chat's own values shown in This chat
        var shown = lcs && typeof lcs.shownAgent === 'function' ? lcs.shownAgent(agent) : Promise.resolve(agent);
        Promise.all([jsonFetch(capUrl), shown]).then(function (got) {
            if (!host.isConnected) { return; }
            host.textContent = '';
            paintChatModelSection(host, agent);
            paintControls(host, got[1] || agent, got[0] || {});
        });
    }

    function savedModelOf(agent) {
        if (window.ChatModelMenu && typeof window.ChatModelMenu.savedModelOf === 'function') {
            return window.ChatModelMenu.savedModelOf(agent);
        }
        return (agent && agent.model) || '';
    }

    function defaultLabelOf(agent) {
        if (window.ChatModelMenu && typeof window.ChatModelMenu.defaultOptionLabel === 'function') {
            return window.ChatModelMenu.defaultOptionLabel(agent);
        }
        return 'Default -- ' + (savedModelOf(agent) || 'agent default');
    }

    function paintChatModelSection(root, agent) {
        var row = el('div', {
            class: 'hr-model-row',
            'data-phone-chat-model': '1',
            style: 'width:100%;box-sizing:border-box;'
        });
        var head = el('div', {
            style: 'display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;'
        });
        head.appendChild(el('h3', { class: 'hr-model-row-title', text: 'Model for this chat', style: 'margin:0;' }));
        var badge = el('span', {
            class: 'hr-phone-model-changed',
            'data-phone-model-changed': '1',
            text: 'changed',
            style: 'font-size:12px;padding:2px 8px;border-radius:999px;border:1px solid currentColor;'
        });
        head.appendChild(badge);
        row.appendChild(head);

        var sel = el('select', {
            class: 'hr-phone-model-select',
            'data-phone-model-select': '1',
            'aria-label': 'Model for this chat',
            style: 'width:100%;min-height:44px;box-sizing:border-box;padding:8px 10px;border-radius:8px;background:var(--hr-surface-2,#27272a);color:inherit;border:1px solid var(--hr-border,#3f3f46);'
        });
        row.appendChild(sel);

        var actions = el('div', {
            style: 'display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;width:100%;box-sizing:border-box;'
        });
        var resetBtn = el('button', {
            type: 'button',
            class: 'hr-model-chip',
            'data-phone-model-reset': '1',
            text: 'Back to default',
            style: 'min-height:44px;flex:1 1 140px;text-transform:none;'
        });
        var saveBtn = el('button', {
            type: 'button',
            class: 'hr-model-chip',
            'data-phone-model-save-default': '1',
            text: 'Save as default',
            style: 'min-height:44px;flex:1 1 140px;text-transform:none;'
        });
        actions.appendChild(resetBtn);
        actions.appendChild(saveBtn);
        row.appendChild(actions);

        var confirmBox = el('div', {
            'data-phone-model-save-confirm': '1',
            style: 'margin-top:8px;padding:8px;border:1px solid var(--hr-border,#3f3f46);border-radius:8px;box-sizing:border-box;'
        });
        confirmBox.hidden = true;
        var diffLine = el('p', { 'data-phone-model-save-diff': '1', style: 'margin:0 0 8px 0;font-size:13px;' });
        var confirmBtns = el('div', { style: 'display:flex;flex-wrap:wrap;gap:8px;' });
        var okBtn = el('button', {
            type: 'button',
            class: 'hr-model-chip',
            'data-phone-model-save-confirm-btn': '1',
            text: 'Save as default',
            style: 'min-height:44px;flex:1 1 120px;text-transform:none;'
        });
        var cancelBtn = el('button', {
            type: 'button',
            class: 'hr-model-chip',
            'data-phone-model-save-cancel-btn': '1',
            text: 'Cancel',
            style: 'min-height:44px;flex:1 1 100px;text-transform:none;'
        });
        confirmBtns.appendChild(okBtn);
        confirmBtns.appendChild(cancelBtn);
        confirmBox.appendChild(diffLine);
        confirmBox.appendChild(confirmBtns);
        row.appendChild(confirmBox);

        var notice = el('p', {
            'data-phone-model-notice': '1',
            role: 'status',
            'aria-live': 'polite',
            style: 'margin:6px 0 0 0;font-size:12px;'
        });
        notice.hidden = true;
        row.appendChild(notice);

        var pendingOld = { model: '', effort: '' };
        var effortRowApi = null;

        function currentEffortOv() {
            if (agent.provider === 'claude_code') return '';
            return (typeof window.getChatActiveEffort === 'function')
                ? (window.getChatActiveEffort(chatId(), agent.id) || '') : '';
        }

        function seatEffortDef() {
            return (window.ChatModelMenu && typeof window.ChatModelMenu.effortOf === 'function')
                ? window.ChatModelMenu.effortOf(agent) : '';
        }

        function syncState() {
            var defModel = savedModelOf(agent);
            var ov = currentOverride(agent.id);
            var effOv = currentEffortOv();
            var modelChanged = !!(ov && ov !== defModel);
            var effortChanged = !!(effOv && effOv !== seatEffortDef());
            var changed = modelChanged || effortChanged;
            badge.hidden = !changed;
            resetBtn.hidden = !changed;
            saveBtn.disabled = !changed;
            if (!changed) confirmBox.hidden = true;
            if (sel.options.length > 0) {
                sel.options[0].textContent = defaultLabelOf(agent);
            }
            var hasOv = modelChanged && Array.prototype.some.call(sel.options, function (o) { return o.value === ov; });
            if (modelChanged && !hasOv) {
                var added = document.createElement('option');
                added.value = ov;
                added.textContent = ov;
                sel.appendChild(added);
                hasOv = true;
            }
            sel.value = hasOv ? ov : '__default__';
            if (effortRowApi && typeof effortRowApi.sync === 'function') effortRowApi.sync();
        }
        syncChatModelUi = syncState;

        function fillSelect(models) {
            var defModel = savedModelOf(agent);
            var ov = currentOverride(agent.id);
            sel.innerHTML = '';
            var defOpt = document.createElement('option');
            defOpt.value = '__default__';
            defOpt.textContent = defaultLabelOf(agent);
            sel.appendChild(defOpt);
            if (window.ModelPickSource && typeof window.ModelPickSource.appendModelOptions === 'function') {
                window.ModelPickSource.appendModelOptions(sel, models || []);
            } else {
                (models || []).forEach(function (m) {
                    var o = document.createElement('option');
                    o.value = m.model_id;
                    o.textContent = m.display_name || m.model_id;
                    sel.appendChild(o);
                });
            }
            if (ov && ov !== defModel && !Array.prototype.some.call(sel.options, function (o) { return o.value === ov; })) {
                var extra = document.createElement('option');
                extra.value = ov;
                extra.textContent = ov;
                sel.appendChild(extra);
            }
            syncState();
        }

        sel.addEventListener('change', function () {
            var val = sel.value === '__default__' ? '' : sel.value;
            if (typeof window.setChatActiveModel === 'function') {
                window.setChatActiveModel(chatId(), agent.id, val);
            }
            if (effortRowApi && typeof effortRowApi.refresh === 'function') effortRowApi.refresh();
            syncState();
        });

        resetBtn.addEventListener('click', function () {
            if (window.ChatModelChoice && typeof window.ChatModelChoice.clearOverrides === 'function') {
                window.ChatModelChoice.clearOverrides(chatId(), agent.id);
            } else if (typeof window.setChatActiveModel === 'function') {
                window.setChatActiveModel(chatId(), agent.id, '');
            }
            syncState();
        });

        saveBtn.addEventListener('click', function () {
            var ov = currentOverride(agent.id);
            var defModel = savedModelOf(agent);
            var effOv = currentEffortOv();
            var defEff = seatEffortDef();
            var mDiff = (ov && ov !== defModel) ? ov : '';
            var eDiff = (effOv && effOv !== defEff) ? effOv : '';
            if (!mDiff && !eDiff) return;
            pendingOld = { model: defModel, effort: defEff };
            diffLine.textContent = (window.ChatEffortMenu && window.ChatEffortMenu.buildSavePreview)
                ? window.ChatEffortMenu.buildSavePreview(defModel, mDiff, defEff, eDiff)
                : ('Model: ' + (defModel || 'default') + ' -> ' + mDiff);
            confirmBox.hidden = false;
        });

        cancelBtn.addEventListener('click', function () {
            confirmBox.hidden = true;
        });

        okBtn.addEventListener('click', function () {
            var ov = currentOverride(agent.id);
            var effOv = currentEffortOv();
            var defModel = savedModelOf(agent);
            var defEff = seatEffortDef();
            var mDiff = (ov && ov !== defModel) ? ov : '';
            var eDiff = (effOv && effOv !== defEff) ? effOv : '';
            if ((!mDiff && !eDiff) || !window.ChatModelMenu || typeof window.ChatModelMenu.saveAsDefault !== 'function') return;
            okBtn.disabled = true;
            window.ChatModelMenu.saveAsDefault(agent.id, pendingOld, { model: mDiff, effort: eDiff }).then(function (res) {
                okBtn.disabled = false;
                confirmBox.hidden = true;
                notice.textContent = res.ok ? res.message : res.error;
                notice.hidden = false;
                syncState();
            });
        });

        fillSelect([]);
        root.appendChild(row);
        if (window.PhoneEffortRow && typeof window.PhoneEffortRow.mount === 'function') {
            effortRowApi = window.PhoneEffortRow.mount(row, agent, syncState);
            if (effortRowApi && effortRowApi.row) row.insertBefore(effortRowApi.row, actions);
        }
        if (window.ModelPickSource && typeof window.ModelPickSource.resolveModels === 'function') {
            window.ModelPickSource.resolveModels(agent).then(function (resolved) {
                if (!row.isConnected) return;
                fillSelect((resolved && resolved.models) || []);
            }).catch(function () { });
        }
    }

    function paintControls(root, agent, cap) {
        if (!agent) { return; }
        cap = cap || {};
        if (cap.supports_reasoning_effort) {
            var effortNow = (agent.parameters && agent.parameters.reasoning_effort) || 'medium';
            var effortVals = ['low', 'medium', 'high'];
            if (cap.is_max_effort_capable) { effortVals.push('max'); }
            root.appendChild(chipRow('Effort', 'data-hr-effort', effortVals, effortNow, function (v) {
                writeParam(agent, { reasoning_effort: v });
            }));
        }
        if (cap.supports_thinking_config && Array.isArray(cap.thinking_levels)
                && cap.thinking_levels.length) {
            var levels = cap.thinking_levels;
            var storedLvl = agent.parameters && agent.parameters.thinking_level;
            var thinkNow = (storedLvl && levels.indexOf(storedLvl) !== -1)
                ? storedLvl : (cap.thinking_level_default || levels[levels.length - 1]);
            root.appendChild(chipRow('Thinking level', 'data-hr-thinking', levels, thinkNow, function (v) {
                writeParam(agent, { thinking_level: v });
            }));
        }
        if (cap.temperature_max != null) {
            root.appendChild(tempRow(agent, cap));
        }
    }

    function jsonFetch(url) {
        return fetch(url).then(function (r) { return r.ok ? r.json() : null; })
            .catch(function () { return null; });
    }

    function fill() {
        var body = document.getElementById('hr-sheet-body');
        if (!body) { return; }
        var gen = ++fillGen;
        var root = document.getElementById('hr-model-sheet');
        if (!root) {
            root = el('div', { id: 'hr-model-sheet', class: 'hr-model-sheet' });
            /* aimakeup b2: the model rows stay under the Model head, above the Persona part */
            body.insertBefore(root, body.querySelector(':scope > [data-mkp-phone-who]'));
        }
        root.textContent = '';

        var loadAgents = jsonFetch('/api/agents').then(function (data) {
            if (gen !== fillGen) { return chatAgents(); }
            var list = (data && (data.agents || data)) || [];
            if (Array.isArray(list) && list.length) { window._cachedAgents = list; }
            return chatAgents();
        });

        loadAgents.then(function (list) {
            if (gen !== fillGen) { return; }
            paintPicker(root, list);
            root.appendChild(el('div', { id: 'hr-model-controls' }));
            var agentId = window.activeAgentId;
            var agent = null;
            for (var i = 0; i < list.length; i++) {
                if (list[i].id === agentId) { agent = list[i]; break; }
            }
            if (!agent) { agent = list[0] || null; }
            if (agent) { refillControls(agent); }
        });
    }

    function onSheetAttr() {
        if (document.body.getAttribute('data-sheet') === 'model') { fill(); }
    }

    function boot() {
        if (watching) { return; }
        watching = true;
        var obs = new MutationObserver(onSheetAttr);
        obs.observe(document.body, { attributes: true, attributeFilter: ['data-sheet'] });
        window.addEventListener('activeAgentChanged', function (e) {
            if (document.body.getAttribute('data-sheet') !== 'model') { return; }
            paintSelected();
            var agent = e && e.detail;
            if (agent && agent.id) { refillControls(agent); }
        });
        document.addEventListener('hyperrelay:roster-updated', function (e) {
            if (e && e.detail && e.detail.source === SOURCE) { return; }
            if (document.body.getAttribute('data-sheet') === 'model') { fill(); }
        });
        document.addEventListener('hr:makeupScopeChanged', function () {   // persona d1
            if (document.body.getAttribute('data-sheet') === 'model') { fill(); }
        });
        document.addEventListener('hyperrelay:chat-model-choice-loaded', function () {
            if (document.body.getAttribute('data-sheet') === 'model' && typeof syncChatModelUi === 'function') {
                syncChatModelUi();
            }
        });
        document.addEventListener('hyperrelay:chat-model-choice-changed', function () {
            if (document.body.getAttribute('data-sheet') === 'model' && typeof syncChatModelUi === 'function') {
                syncChatModelUi();
            }
        });
        onSheetAttr();
    }

    window.PhoneModelSheet = { fill: fill, sync: onSheetAttr };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
