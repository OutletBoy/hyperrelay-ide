/*
 * chat-model-menu.js -- In-chat per-(chat, agent) model menu (B5-iii-a + modeldefaults part b).
 *
 * Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
 *
 * B3: Shows "Default -- <model>, <effort>" first, a "changed" mark when an
 *     override is active, "Back to default" (one click), and resets to Default
 *     when re-picking a seat in #target-selector (D2) while keeping saved
 *     overrides when reopening an existing chat (D6).
 * B4: "Save as default" previews "Model: <old> -> <new>", checks seat
 *     existence and freshness on the server, saves through /api/agents/manage
 *     (parameters.claude_code_model for Claude Code), clears the chat override,
 *     and shows "Saved as <seat>'s default".
 * B5: When roster-updated changes the picked seat's default model while this
 *     chat is on Default, appends one quiet inline line
 *     "<seat>'s default is now <model>." (never mid-reply, never on replay,
 *     never for another seat or an overridden chat).
 *
 * Classic script; loads after model-pick-source.js, chat-model-choice.js, and
 * agent-roster.js in index.html.
 */
(function () {
    'use strict';

    const NO_AGENT_SENTINEL = '__none__';
    const CHAT_MODEL_DEFAULT_SENTINEL = '__default__';
    const _chatModelListCache = {};   // agent_id -> [{model_id, display_name}]
    let _chatModelPopulateGen = 0;    // R9-light: bumps on agent-change/populate/cache-clear
    let _lastReflectedAgentId = '';
    const _knownSeatDefaults = {};    // agent_id -> last observed saved default model
    let _selfSavingDefault = null;    // { seat, model } while our Save as default completes
    let _pendingQuietLine = null;     // { seatId, seatName, model } held while a reply streams
    let _streamWaitTimer = null;
    let _confirmContext = null;       // { agentId, seatName, oldDefault, newModel }

    function _chatModelSelectorEl() {
        return document.getElementById('chat-model-selector');
    }

    function _currentChatId() {
        return window.currentChat || 'default.json';
    }

    function _findAgent(agentId) {
        if (!agentId) return null;
        var list = Array.isArray(window._cachedAgents) ? window._cachedAgents : [];
        for (var i = 0; i < list.length; i++) {
            if (list[i] && list[i].id === agentId) return list[i];
        }
        return null;
    }

    function savedModelOf(agent) {
        if (!agent) return '';
        if (agent.provider === 'claude_code' && agent.parameters && agent.parameters.claude_code_model) {
            return String(agent.parameters.claude_code_model);
        }
        return String(agent.model || '');
    }

    function effortOf(agent) {
        var p = agent && agent.parameters;
        if (!p || typeof p !== 'object') return '';
        var raw = p.reasoning_effort || p.thinking_level || '';
        return typeof raw === 'string' ? raw.trim() : '';
    }

    function defaultOptionLabel(agent) {
        var model = savedModelOf(agent);
        var effort = effortOf(agent);
        if (!model) return 'Default -- agent default';
        return effort ? ('Default -- ' + model + ', ' + effort) : ('Default -- ' + model);
    }

    function _chatModelDefaultFor(agentId) {
        return savedModelOf(_findAgent(agentId));
    }

    function _seedKnownDefaults() {
        var list = Array.isArray(window._cachedAgents) ? window._cachedAgents : [];
        for (var i = 0; i < list.length; i++) {
            var a = list[i];
            if (a && a.id) _knownSeatDefaults[a.id] = savedModelOf(a);
        }
    }

    function _seedMissingKnownDefaults() {
        var list = Array.isArray(window._cachedAgents) ? window._cachedAgents : [];
        for (var i = 0; i < list.length; i++) {
            var a = list[i];
            if (a && a.id && !(a.id in _knownSeatDefaults)) {
                _knownSeatDefaults[a.id] = savedModelOf(a);
            }
        }
    }

    function _show(node, on) {
        if (!node) return;
        node.hidden = !on;
        if (node.hasAttribute('data-show-display')) node.style.display = on ? node.getAttribute('data-show-display') : 'none';
        if (on) node.removeAttribute('hidden');
        else node.setAttribute('hidden', 'true');
    }

    function _ensureControls() {
        var sel = _chatModelSelectorEl();
        if (!sel || !sel.parentNode) return null;
        var parent = sel.parentNode;
        var controls = parent.querySelector('[data-chat-model-controls]');
        if (controls) return controls;

        controls = document.createElement('span');
        controls.className = 'hr-chat-model-controls';
        controls.setAttribute('data-chat-model-controls', '1');
        controls.style.display = 'inline-flex';
        controls.style.alignItems = 'center';
        controls.style.gap = '6px';
        controls.style.marginLeft = '6px';
        controls.style.flexWrap = 'wrap';

        var badge = document.createElement('span');
        badge.className = 'hr-chat-model-changed';
        badge.setAttribute('data-chat-model-changed', '1');
        badge.textContent = 'changed';
        badge.style.fontSize = '11px';
        badge.style.padding = '1px 6px';
        badge.style.borderRadius = '999px';
        badge.style.border = '1px solid currentColor';
        badge.style.opacity = '0.85';
        _show(badge, false);

        var resetBtn = document.createElement('button');
        resetBtn.type = 'button';
        resetBtn.className = 'hr-chat-model-btn';
        resetBtn.setAttribute('data-chat-model-reset', '1');
        resetBtn.textContent = 'Back to default';
        resetBtn.style.fontSize = '11px';
        resetBtn.style.padding = '2px 7px';
        resetBtn.style.cursor = 'pointer';
        _show(resetBtn, false);
        resetBtn.addEventListener('click', function () {
            var aid = window.activeAgentId;
            if (!aid || aid === NO_AGENT_SENTINEL) return;
            _closeConfirm();
            var chat = _currentChatId();
            if (window.ChatModelChoice && typeof window.ChatModelChoice.clearOverrides === 'function') {
                window.ChatModelChoice.clearOverrides(chat, aid);
            } else if (typeof window.setChatActiveModel === 'function') {
                window.setChatActiveModel(chat, aid, '');
            }
            _reflectChatModelForActiveAgent();
        });

        var saveBtn = document.createElement('button');
        saveBtn.type = 'button';
        saveBtn.className = 'hr-chat-model-btn';
        saveBtn.setAttribute('data-chat-model-save-default', '1');
        saveBtn.textContent = 'Save as default';
        saveBtn.disabled = true;
        saveBtn.style.fontSize = '11px';
        saveBtn.style.padding = '2px 7px';
        saveBtn.style.cursor = 'pointer';
        saveBtn.addEventListener('click', _openConfirm);

        var confirmBar = document.createElement('span');
        confirmBar.className = 'hr-chat-model-confirm';
        confirmBar.setAttribute('data-chat-model-save-confirm', '1');
        confirmBar.setAttribute('data-show-display', 'inline-flex'); // _show sets display, so hidden holds
        confirmBar.style.alignItems = 'center';
        confirmBar.style.gap = '6px';
        confirmBar.style.fontSize = '11px';
        _show(confirmBar, false);

        var diffText = document.createElement('span');
        diffText.setAttribute('data-chat-model-save-diff', '1');

        var confirmBtn = document.createElement('button');
        confirmBtn.type = 'button';
        confirmBtn.setAttribute('data-chat-model-save-confirm-btn', '1');
        confirmBtn.textContent = 'Save as default';
        confirmBtn.style.fontSize = '11px';
        confirmBtn.style.padding = '2px 7px';
        confirmBtn.style.cursor = 'pointer';
        confirmBtn.addEventListener('click', _commitConfirm);

        var cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.setAttribute('data-chat-model-save-cancel-btn', '1');
        cancelBtn.textContent = 'Cancel';
        cancelBtn.style.fontSize = '11px';
        cancelBtn.style.padding = '2px 7px';
        cancelBtn.style.cursor = 'pointer';
        cancelBtn.addEventListener('click', _closeConfirm);

        confirmBar.appendChild(diffText);
        confirmBar.appendChild(confirmBtn);
        confirmBar.appendChild(cancelBtn);

        var notice = document.createElement('span');
        notice.className = 'hr-chat-model-notice';
        notice.setAttribute('data-chat-model-notice', '1');
        notice.setAttribute('role', 'status');
        notice.setAttribute('aria-live', 'polite');
        notice.style.fontSize = '12px';
        notice.style.opacity = '0.9';
        _show(notice, false);

        controls.appendChild(badge);
        controls.appendChild(resetBtn);
        controls.appendChild(saveBtn);
        controls.appendChild(confirmBar);
        controls.appendChild(notice);

        if (sel.nextSibling) parent.insertBefore(controls, sel.nextSibling);
        else parent.appendChild(controls);
        return controls;
    }

    function _showNotice(text) {
        var controls = _ensureControls();
        if (!controls) return;
        var note = controls.querySelector('[data-chat-model-notice]');
        if (!note) return;
        note.textContent = text;
        _show(note, !!text);
    }

    function _closeConfirm() {
        _confirmContext = null;
        var controls = document.querySelector('[data-chat-model-controls]');
        if (!controls) return;
        _show(controls.querySelector('[data-chat-model-save-confirm]'), false);
    }

    function _activeEffort(chat, agentId) {
        return (typeof window.getChatActiveEffort === 'function')
            ? window.getChatActiveEffort(chat, agentId) : undefined;
    }

    function _openConfirm() {
        var aid = window.activeAgentId;
        var agent = _findAgent(aid);
        if (!agent) return;
        var chat = _currentChatId();
        var oldModel = savedModelOf(agent);
        var oldEffort = effortOf(agent);
        var ovModel = (typeof window.getChatActiveModel === 'function')
            ? window.getChatActiveModel(chat, aid) : undefined;
        var ovEffort = agent.provider === 'claude_code' ? '' : (_activeEffort(chat, aid) || '');
        var modelDiff = (ovModel && ovModel !== oldModel) ? ovModel : '';
        var effortDiff = (ovEffort && ovEffort !== oldEffort) ? ovEffort : '';
        if (!modelDiff && !effortDiff) return;
        var controls = _ensureControls();
        if (!controls) return;
        _confirmContext = {
            agentId: aid,
            oldExpected: { model: oldModel, effort: oldEffort },
            nextChoices: { model: modelDiff, effort: effortDiff }
        };
        var diff = controls.querySelector('[data-chat-model-save-diff]');
        if (diff) {
            diff.textContent = (window.ChatEffortMenu && window.ChatEffortMenu.buildSavePreview)
                ? window.ChatEffortMenu.buildSavePreview(oldModel, modelDiff, oldEffort, effortDiff)
                : ('Model: ' + (oldModel || 'default') + ' -> ' + modelDiff);
        }
        _show(controls.querySelector('[data-chat-model-save-confirm]'), true);
    }

    async function _commitConfirm() {
        if (!_confirmContext) return;
        var ctx = _confirmContext;
        var controls = _ensureControls();
        var btn = controls && controls.querySelector('[data-chat-model-save-confirm-btn]');
        if (btn) btn.disabled = true;
        var result = await saveAsDefault(ctx.agentId, ctx.oldExpected, ctx.nextChoices);
        if (btn) btn.disabled = false;
        _closeConfirm();
        _showNotice(result.ok ? result.message : result.error);
    }

    async function saveAsDefault(agentId, expectedOld, nextChoices) {
        var exp = (expectedOld && typeof expectedOld === 'object')
            ? expectedOld : { model: expectedOld || '', effort: '' };
        var nxt = (nextChoices && typeof nextChoices === 'object')
            ? nextChoices : { model: nextChoices || '', effort: '' };
        var wantModel = String(nxt.model || '').trim();
        var wantEffort = String(nxt.effort || '').trim().toLowerCase();
        if (!agentId || (!wantModel && !wantEffort)) {
            return { ok: false, error: 'Choose a change first.' };
        }
        var freshAgents = null;
        try {
            var r = await fetch('/api/agents?include_disabled=true');
            if (r && r.ok) {
                var d = await r.json();
                if (d && Array.isArray(d.agents)) freshAgents = d.agents;
            }
        } catch (_) { }

        var fresh = null;
        var sourceList = freshAgents || (Array.isArray(window._cachedAgents) ? window._cachedAgents : []);
        for (var i = 0; i < sourceList.length; i++) {
            if (sourceList[i] && sourceList[i].id === agentId) { fresh = sourceList[i]; break; }
        }
        if (!fresh) return { ok: false, error: "That seat was deleted; keeping this chat's model." };

        var freshModel = savedModelOf(fresh);
        var freshEffort = effortOf(fresh);
        if ((exp.model && freshModel && freshModel !== exp.model)
            || (exp.effort && freshEffort && freshEffort !== exp.effort)) {
            if (freshAgents) { window._cachedAgents = freshAgents; _seedKnownDefaults(); }
            _reflectChatModelForActiveAgent();
            return { ok: false, error: "Another window changed this seat's default first -- reloaded." };
        }
        var modelChanging = !!(wantModel && wantModel !== freshModel);
        var effortChanging = !!(wantEffort && wantEffort !== freshEffort);
        if (!modelChanging && !effortChanging) {
            return { ok: false, error: 'That choice is already the default.' };
        }
        if (effortChanging && window.ChatEffortMenu && window.ChatEffortMenu.validateEffortForSave) {
            var check = await window.ChatEffortMenu.validateEffortForSave(
                fresh, modelChanging ? wantModel : freshModel, wantEffort
            );
            if (!check.ok) return check;
        }

        var patch = {};
        if (modelChanging) patch.model = wantModel;
        if ((modelChanging && fresh.provider === 'claude_code') || effortChanging) {
            patch.parameters = Object.assign({}, fresh.parameters || {});
            if (modelChanging && fresh.provider === 'claude_code') patch.parameters.claude_code_model = wantModel;
            if (effortChanging) patch.parameters.reasoning_effort = wantEffort;
        }

        if (modelChanging) _selfSavingDefault = { seat: agentId, model: wantModel };
        var res = null;
        try {
            res = await fetch('/api/agents/manage', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'update', agent_id: agentId, agent: patch })
            });
        } catch (_) { res = null; }
        if (!res || !res.ok) {
            _selfSavingDefault = null;
            var errMsg = '';
            if (res) {
                try {
                    var body = await res.json();
                    if (body && typeof body.error === 'string') errMsg = body.error.trim();
                } catch (_) { }
            }
            return { ok: false, error: errMsg || 'Could not save as default. Try again.' };
        }

        var cached = _findAgent(agentId);
        if (cached) {
            if (modelChanging) cached.model = wantModel;
            if (patch.parameters) cached.parameters = Object.assign({}, cached.parameters || {}, patch.parameters);
        }
        if (modelChanging) _knownSeatDefaults[agentId] = wantModel;
        var chat = _currentChatId();
        if (window.ChatModelChoice && typeof window.ChatModelChoice.clearOverrides === 'function') {
            await window.ChatModelChoice.clearOverrides(chat, agentId);
        } else if (typeof window.setChatActiveModel === 'function') {
            await window.setChatActiveModel(chat, agentId, '');
        }
        _reflectChatModelForActiveAgent();
        if (window.ChatEffortMenu && window.ChatEffortMenu.refresh) window.ChatEffortMenu.refresh(agentId);
        return { ok: true, message: "Saved as " + (fresh.name || agentId) + "'s default" };
    }

    function _syncMenuActionState(agentId, override, defaultModel) {
        var controls = _ensureControls();
        if (!controls) return;
        var hasAgent = !!agentId && agentId !== NO_AGENT_SENTINEL;
        var agent = _findAgent(agentId);
        var ovEffort = (hasAgent && agent && agent.provider !== 'claude_code')
            ? (_activeEffort(_currentChatId(), agentId) || '') : '';
        var effortChanged = !!(ovEffort && ovEffort !== effortOf(agent));
        var overridden = !!(hasAgent && ((override && override !== defaultModel) || effortChanged));
        var seatName = (agent && agent.name) || agentId || 'this seat';

        _show(controls.querySelector('[data-chat-model-changed]'), overridden);
        _show(controls.querySelector('[data-chat-model-reset]'), overridden);

        var saveBtn = controls.querySelector('[data-chat-model-save-default]');
        if (saveBtn) {
            _show(saveBtn, hasAgent);
            saveBtn.disabled = !overridden;
            saveBtn.setAttribute('aria-label', 'Save as default for ' + seatName);
        }
        if (!overridden) _closeConfirm();
    }

    // Show the selector only when the ACTIVE agent's provider has >1 model. Before
    // the first fetch (cache unknown) the control stays openable so the user can
    // trigger the populate; once the count is known it is gated on >1.
    function _syncChatModelDropdownVisibility(agentId) {
        const sel = _chatModelSelectorEl();
        if (!sel) return;
        if (!agentId || agentId === NO_AGENT_SENTINEL) { sel.hidden = true; return; }
        const cached = _chatModelListCache[agentId];
        if (cached === undefined) { sel.hidden = false; return; }  // unknown -> openable
        sel.hidden = !window.ModelPickSource.warrantsSwitcher(cached);
    }

    // B5-iii-b1 Sec-15: reveal/hide the possibly-retired badge beside the dropdown (WARN, never swap).
    function _syncChatModelRetiredBadge(on) {
        window.ModelPickSource.toggleRetiredBadge(document.getElementById('chat-model-retired-badge'), on);
    }

    // Render the option list (chat-default first, then discovered models) and
    // reflect the persisted per-(chat, agent) override.
    function _renderChatModelOptions(agentId, models) {
        const sel = _chatModelSelectorEl();
        if (!sel) return;
        const chat = _currentChatId();
        const agent = _findAgent(agentId) || { id: agentId };
        const defaultModel = savedModelOf(agent);
        let override = (typeof window.getChatActiveModel === 'function')
            ? window.getChatActiveModel(chat, agentId) : undefined;

        sel.innerHTML = '';
        const defOpt = document.createElement('option');
        defOpt.value = CHAT_MODEL_DEFAULT_SENTINEL;
        defOpt.textContent = defaultOptionLabel(agent);
        sel.appendChild(defOpt);

        window.ModelPickSource.appendModelOptions(sel, models);

        const has = (v) => Array.from(sel.options).some(o => o.value === v);
        if (override && override !== defaultModel && Array.isArray(models) && models.length > 0 && !has(override)) {
            var seatName = agent.name || agentId;
            var goneModel = override;
            override = '';
            if (typeof window.setChatActiveModel === 'function') {
                window.setChatActiveModel(chat, agentId, '');
            }
            _showNotice(goneModel + ' is not offered by ' + seatName + ' any more; using its default');
        }
        sel.value = (override && override !== defaultModel && has(override))
            ? override : CHAT_MODEL_DEFAULT_SENTINEL;
        _syncChatModelDropdownVisibility(agentId);
        _syncMenuActionState(agentId, override, defaultModel);
    }

    // Fetch the provider's model list on OPEN and populate. Guarded: a populate for
    // a superseded agent (user switched agents mid-fetch) is discarded.
    async function _populateChatModelSelector() {
        const sel = _chatModelSelectorEl();
        const agentId = window.activeAgentId;
        if (!sel || !agentId || agentId === NO_AGENT_SENTINEL) return;
        const gen = ++_chatModelPopulateGen;
        const wasHidden = sel.hidden;
        sel.classList.add('composer-select-loading');
        try {
            const agent = _findAgent(agentId) || { id: agentId };
            const resolved = await window.ModelPickSource.resolveModels(agent);
            if (gen !== _chatModelPopulateGen || window.activeAgentId !== agentId) return;  // stale -- agent switched mid-fetch
            const models = resolved.models;
            _chatModelListCache[agentId] = models;
            _renderChatModelOptions(agentId, models);
            _syncChatModelRetiredBadge(resolved.possiblyRetired);
        } catch (err) {
            if (gen !== _chatModelPopulateGen) return;
            console.warn('[B5-iii-a] model list fetch failed:', err);
            sel.hidden = wasHidden;
        } finally {
            if (gen === _chatModelPopulateGen) sel.classList.remove('composer-select-loading');
        }
    }

    // Change handler: write ONLY the per-(chat, agent) override map. It NEVER writes
    // the durable default or mutates the roster record -- Settings owns the default.
    function _onChatModelSelected(modelId) {
        const agentId = window.activeAgentId;
        if (!agentId || agentId === NO_AGENT_SENTINEL) return;
        const chat = _currentChatId();
        const defaultModel = _chatModelDefaultFor(agentId);
        const override = (modelId && modelId !== CHAT_MODEL_DEFAULT_SENTINEL && modelId !== defaultModel)
            ? modelId : '';
        if (typeof window.setChatActiveModel === 'function') {
            window.setChatActiveModel(chat, agentId, override);
        }
        _syncMenuActionState(agentId, override, defaultModel);
        if (typeof window.showToast === 'function') {
            const label = override
                ? ('Model for this chat: ' + override)
                : 'Reverted to the agent default for this chat';
            window.showToast(label, 'info');
        }
    }

    // Reflect the active agent's state (called on agent-change / roster-updated /
    // chat-changed / initial load).
    function _reflectChatModelForActiveAgent() {
        const sel = _chatModelSelectorEl();
        if (!sel) return;
        _seedMissingKnownDefaults();
        const agentId = window.activeAgentId;
        if ((agentId || '') !== _lastReflectedAgentId) {
            _lastReflectedAgentId = agentId || '';
            _chatModelPopulateGen++;
        }
        _syncChatModelRetiredBadge(false);
        const chat = _currentChatId();
        if (!agentId || agentId === NO_AGENT_SENTINEL) {
            sel.hidden = true;
            sel.innerHTML = '';
            _syncMenuActionState('', '', '');
            return;
        }
        const cached = _chatModelListCache[agentId];
        if (cached !== undefined) {
            _renderChatModelOptions(agentId, cached);
            return;
        }
        const agent = _findAgent(agentId) || { id: agentId };
        const override = (typeof window.getChatActiveModel === 'function')
            ? window.getChatActiveModel(chat, agentId) : undefined;
        const defaultModel = savedModelOf(agent);
        sel.innerHTML = '';
        const defOpt = document.createElement('option');
        defOpt.value = CHAT_MODEL_DEFAULT_SENTINEL;
        defOpt.textContent = defaultOptionLabel(agent);
        sel.appendChild(defOpt);
        if (override && override !== defaultModel) {
            const opt = document.createElement('option');
            opt.value = override;
            opt.textContent = override;
            sel.appendChild(opt);
            sel.value = override;
        } else {
            sel.value = CHAT_MODEL_DEFAULT_SENTINEL;
        }
        sel.hidden = false;
        _syncMenuActionState(agentId, override, defaultModel);
    }
    window._reflectChatModelForActiveAgent = _reflectChatModelForActiveAgent;

    window.clearChatModelListCache = function (agentId) {
        _chatModelPopulateGen++;
        if (agentId) {
            delete _chatModelListCache[agentId];
        } else {
            Object.keys(_chatModelListCache).forEach(function (k) { delete _chatModelListCache[k]; });
        }
        _reflectChatModelForActiveAgent();
    };

    /* ---- B5: Quiet line when active seat's default changes elsewhere ---- */

    function _isStreamingNow() {
        if (window.isStreaming === true || window._isStreaming === true) return true;
        return document.querySelectorAll('.streaming-indicator:not(.hidden)').length > 0;
    }

    function _emitQuietLine(info) {
        if (!info || !info.model) return;
        var host = document.getElementById('chat-history') || document.getElementById('chat-messages');
        var text = info.seatName + "'s default is now " + info.model + ".";
        if (host) {
            var line = document.createElement('div');
            line.className = 'hr-default-changed-line';
            line.setAttribute('data-default-changed-line', '1');
            line.setAttribute('data-seat', info.seatId);
            line.setAttribute('data-model', info.model);
            line.setAttribute('role', 'status');
            line.setAttribute('aria-live', 'polite');
            line.style.fontSize = '12px';
            line.style.opacity = '0.8';
            line.style.padding = '4px 10px';
            line.style.margin = '4px 0';
            line.textContent = text;
            host.appendChild(line);
        } else {
            _showNotice(text);
        }
    }

    function _flushPendingQuietLine() {
        if (!_pendingQuietLine) return;
        if (_isStreamingNow()) return;
        var item = _pendingQuietLine;
        _pendingQuietLine = null;
        if (_streamWaitTimer) {
            clearInterval(_streamWaitTimer);
            _streamWaitTimer = null;
        }
        _emitQuietLine(item);
    }

    function _onRosterUpdatedForQuietLine() {
        var activeId = window.activeAgentId;
        var activeAgent = _findAgent(activeId);
        var prevDefault = activeId ? _knownSeatDefaults[activeId] : '';
        var newDefault = activeAgent ? savedModelOf(activeAgent) : '';

        _seedKnownDefaults();

        if (!activeId || activeId === NO_AGENT_SENTINEL || !activeAgent) return;
        if (!prevDefault || !newDefault || newDefault === prevDefault) return;

        if (_selfSavingDefault && _selfSavingDefault.seat === activeId && _selfSavingDefault.model === newDefault) {
            _selfSavingDefault = null;
            return;
        }

        var override = (typeof window.getChatActiveModel === 'function')
            ? window.getChatActiveModel(_currentChatId(), activeId) : undefined;
        if (override && override !== prevDefault && override !== newDefault) {
            return; // Chat has an override in force: keep it, show nothing.
        }

        var info = {
            seatId: activeId,
            seatName: activeAgent.name || activeId,
            model: newDefault
        };
        if (_isStreamingNow()) {
            _pendingQuietLine = info;
            if (!_streamWaitTimer) {
                _streamWaitTimer = setInterval(_flushPendingQuietLine, 200);
            }
            return;
        }
        _emitQuietLine(info);
    }

    function _bindTargetRepick() {
        var target = document.getElementById('target-selector');
        if (!target || target.dataset.mdbRepickBound === '1') return;
        target.dataset.mdbRepickBound = '1';
        target.addEventListener('change', function () {
            var aid = target.value;
            if (!aid || aid === NO_AGENT_SENTINEL) return;
            // D2: re-picking a seat in the picker starts that seat on Default.
            var chat = _currentChatId();
            if (window.ChatModelChoice && typeof window.ChatModelChoice.clearOverrides === 'function') {
                window.ChatModelChoice.clearOverrides(chat, aid);
            } else if (typeof window.setChatActiveModel === 'function') {
                window.setChatActiveModel(chat, aid, '');
            }
            _reflectChatModelForActiveAgent();
        });
    }

    // Wire the selector once the DOM is ready.
    function _initChatModelDropdown() {
        const sel = _chatModelSelectorEl();
        if (!sel || sel.dataset.aafWired === '1') return;
        sel.dataset.aafWired = '1';
        _ensureControls();
        _bindTargetRepick();
        _seedKnownDefaults();
        sel.addEventListener('mousedown', _populateChatModelSelector);
        sel.addEventListener('focus', _populateChatModelSelector);
        sel.addEventListener('change', function () { _onChatModelSelected(this.value); });
        window.addEventListener('activeAgentChanged', function () {
            _seedKnownDefaults();
            _reflectChatModelForActiveAgent();
        });
        document.addEventListener('hyperrelay:roster-updated', function () {
            _onRosterUpdatedForQuietLine();
            _reflectChatModelForActiveAgent();
        });
        document.addEventListener('hyperrelay:chat-model-choice-loaded', _reflectChatModelForActiveAgent);
        document.addEventListener('hyperrelay:chat-model-choice-changed', _reflectChatModelForActiveAgent);
        document.addEventListener('hyperrelay:chat-model-choice-notice', function (ev) {
            var text = ev && ev.detail && ev.detail.text;
            if (text) _showNotice(text);
        });
        document.addEventListener('hyperrelay:stream-done', _flushPendingQuietLine);
        _reflectChatModelForActiveAgent();
    }

    window.ChatModelMenu = {
        defaultOptionLabel: defaultOptionLabel,
        savedModelOf: savedModelOf,
        effortOf: effortOf,
        saveAsDefault: saveAsDefault
    };

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', _initChatModelDropdown);
        } else {
            _initChatModelDropdown();
        }
    }
})();
