// js/ui/llm-controls-section.js
// Sprint 12.7 S1 -- per-LLM controls section of the Mode Control Hub.
// S1 = Effort tier row only (Role/Temp/Budget/Ext-thinking land in S2;
// Web search in S2.5). Reuses cognitive-params' renderEffortDropdown +
// the capability endpoint; persists through the same /api/agents/manage
// path the settings modal uses; emits hyperrelay:roster-updated so both
// surfaces repaint from roster (single source of truth -- no local copy).

(function () {
    'use strict';

    var _container = null;
    var _withRole = true;
    var _SOURCE = 'mode-hub';  // tag our own roster-updated writes to skip self-echo
    // persona d1: in the make-up panel's This chat scope every control here saves to THIS
    // chat (model-choice.json: server/chat_model_choice.py params, and its effort), never
    // the profile; the request reads the chat's value first (makeup/resolve.py
    // with_chat_params). The profile changes only in Model's defaults, or through Make
    // these my defaults. _chatEntry: this chat's own values for the shown model.
    var _chatEntry = null;
    var _chatError = '';
    var _LABELS = { temperature: 'Temperature', top_p: 'Top-p', reasoning_effort: 'Effort',
        extended_thinking_enabled: 'Extended thinking', thinking_level: 'Thinking level' };
    var TOP_P_HELP = 'Top-p: how wide a pool of words the AI picks from -- lower is more focused. '
        + 'Change temperature or top-p, not both: leave the other at its default.';

    function _effortLabel(tier) {
        return tier ? (tier.charAt(0).toUpperCase() + tier.slice(1)) : tier;
    }
    // The shared dropdown renders low/medium/high/max (no xhigh). Map a sovereign
    // 'xhigh' to the nearest RENDERABLE tier <= it for DISPLAY only ('high'); the
    // stored value stays 'xhigh' (sovereignty -- we never write here). Prevents the
    // renderEffortDropdown 'xhigh' -> fallback-label-'MEDIUM' misrender. Full xhigh
    // exposure is a §14 backlog item.
    function _displayTier(tier) {
        return (tier === 'xhigh') ? 'high' : tier;
    }

    // S2c-ii migration (the deliberate swap-out S2b flagged): the per-provider temperature
    // range now comes from the server-computed capability descriptor (cap.temperature_max),
    // NOT a client constant. The registry landed (cap-parity), so _appendTemperatureRow reads
    // cap.temperature_max directly -- ONE source of truth across the hub + both Settings views.
    // S2c-i SEAM (now live): Anthropic pins temperature to 1.0 when Extended thinking is ON
    // (section 5 matrix, Messages API). Returns the pin reason; '' when not pinned.
    // _appendTemperatureRow CONSUMES this -- a non-empty reason renders the slider + number
    // disabled at the pinned 1.0 with the reason shown (the S2b disabled-render; S2c-i only
    // flips the CONDITION). Provider read from the capability descriptor.
    function _temperatureDisabledReason(agent, cap) {
        var isAnthropic = cap && String(cap.provider || '').toLowerCase() === 'anthropic';
        var extOn = !!(agent && agent.parameters && agent.parameters.extended_thinking_enabled);
        return (isAnthropic && extOn) ? 'Pinned to 1.0 by Extended thinking' : '';
    }

    function _activeAgentId() {
        var sel = document.getElementById('target-selector');
        var id = sel ? sel.value : '';
        return (!id || id === '__none__') ? null : id;
    }

    /* persona b2: opts.role === false leaves the Role row out (the make-up panel's Model
     * part and the phone's Model sheet: the role is in the Persona part now). */
    function mount(container, opts) {
        if (!container) return;
        _container = container;
        _withRole = !(opts && opts.role === false);
        _renderForActive();
    }

    function _renderPlaceholder(msg) {
        if (_container) _container.innerHTML =
            '<div class="mch-llm-placeholder">' + _esc(msg || 'Select a model') + '</div>';
    }

    // SINGLE SOURCE OF TRUTH (spec section 13): the hub is a VIEW over roster.json.
    // It reads the active agent's CURRENT parameters FRESH from the canonical
    // store every time it paints -- NEVER from a stale in-memory agent cache
    // (which can lag a settings-side write, which would (a) show stale effort
    // and (b) resurrect stale sibling params on the merge-before-write).
    function _renderForActive() {
        if (!_container) return;
        var id = _activeAgentId();
        if (!id) { _renderPlaceholder('Select a model to adjust its controls'); return; }
        _container.innerHTML = '<div class="mch-row mch-row-loading">Loading…</div>';
        fetch('/api/agents')
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                var agents = (data && (data.agents || data)) || [];
                var agent = null;
                for (var i = 0; i < agents.length; i++) { if (agents[i].id === id) { agent = agents[i]; break; } }
                if (!agent) { _renderPlaceholder('Model not found'); return; }
                var P = _scope(agent.id);
                if (!P) { _chatEntry = null; _renderAgent(agent); return; }
                return _readChat(P, agent.id).then(function () { _renderAgent(_shown(agent)); });
            })
            .catch(function () { _renderPlaceholder('Could not load model'); });
    }

    function _renderAgent(agent) {
        var name = agent.name || agent.id;
        _container.innerHTML =
            '<div class="mch-section-head">Active LLM · ' + _esc(name) + '</div>' +
            '<div class="mch-llm-rows" data-agent-id="' + _esc(agent.id) + '">' +
                '<div class="mch-row mch-row-loading">Loading capabilities…</div>' +
            '</div>';
        _loadEffort(agent);  // agent.parameters here is FRESH canonical state
    }

    // Capability fetch + control-row mount. The effort row is GATED on the §14 honest
    // capability flag (only providers with a real reasoning_effort knob); Temperature and
    // Role are UNGATED -- they apply to every agent, so they render regardless of effort
    // support (never trapped behind the effort gate). `agent` here is FRESH canonical state.
    function _loadEffort(agent) {
        fetch('/api/engine-rebuild/agent-capabilities/' + encodeURIComponent(agent.id))
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (cap) {
                var rows = _container.querySelector('.mch-llm-rows');
                if (!rows) return;
                rows.innerHTML = '';                  // clear the "Loading capabilities…" row
                if (_chatError) {                     // persona d1: a chat save that failed, said here
                    var err = document.createElement('div');
                    err.className = 'mch-row mch-row-error';
                    err.setAttribute('role', 'alert');
                    err.setAttribute('data-mch-chat-error', '');
                    err.textContent = _chatError;
                    rows.appendChild(err);
                    _chatError = '';
                }
                _appendEffortRow(rows, agent, cap);   // conditional (§14 honest gate)
                _appendThinkingRow(rows, agent, cap); // conditional (§14 honest gate) -- NEW (S2c-i)
                _appendTemperatureRow(rows, agent, cap);  // always (S2c pin seam now live)
                _appendTopPRow(rows, agent, cap);         // persona d1: folded under More
                if (_withRole) _appendRoleRow(rows, agent);   // ungated; async role-list fetch
            })
            .catch(function () {
                var rows = _container.querySelector('.mch-llm-rows');
                if (rows) rows.innerHTML = '<div class="mch-row mch-row-error">Could not load controls</div>';
            });
    }

    function _appendEffortRow(rows, agent, cap) {
        // section 14 HONEST CAPABILITY GATE: show the effort row ONLY when the
        // model actually exposes a reasoning_effort knob. The capability endpoint
        // computes supports_reasoning_effort BEHAVIORALLY (agent_capabilities.py:
        // resolve_effort_for_provider must emit a `reasoning_effort` param at HIGH).
        // It is TRUE for Anthropic-with-thinking + GPT-5 family; FALSE for Gemini
        // (native channel is thinking-config, not an effort tier), Grok (auto-
        // reasons), DeepSeek (auto), and non-thinking Anthropic. The backend
        // validator (_validate_parameters) only persists reasoning_effort for the
        // providers that support it and SILENTLY DROPS it for the rest -- so
        // surfacing the control where supports_reasoning_effort is false would be a
        // FAKE knob that no-ops on save (the gemini "effort won't persist" defect).
        // Do NOT widen this to a provider heuristic (the Settings cognitive-params
        // gate's "any provider except deepseek" shortcut is exactly that anti-
        // pattern, and is a pre-existing latent defect there, not a contract to mirror).
        if (!cap || !cap.supports_reasoning_effort) return;
        var current = (agent.parameters && agent.parameters.reasoning_effort) || 'medium';
        // Ensure the reused combobox's scoped styles exist even if the settings
        // modal was never opened this session (styles-injector is idempotent).
        if (window.CognitiveParams && window.CognitiveParams.ensureCogParamsStyles) {
            window.CognitiveParams.ensureCogParamsStyles();
        }
        // Pass the DISPLAY-mapped value to the shared dropdown (sovereign value
        // unchanged on disk; only the rendered label/selection is mapped).
        var dropdownHtml = (window.CognitiveParams && window.CognitiveParams.renderEffortDropdown)
            ? window.CognitiveParams.renderEffortDropdown(_displayTier(current), !!cap.is_max_effort_capable)
            : '';
        var effortRow = document.createElement('div');
        effortRow.className = 'mch-row mch-row-effort';
        effortRow.innerHTML =
            '<label class="mch-row-label">Effort</label>' +
            '<div class="mch-row-control">' + dropdownHtml + '</div>';
        rows.appendChild(effortRow);
        // Reuse the dropdown's own interaction wiring (open/close/select);
        // read the chosen tier from the selected option and persist it.
        if (window.CognitiveParams && window.CognitiveParams.wireEffortListbox) {
            window.CognitiveParams.wireEffortListbox(effortRow, function () {
                var sel = effortRow.querySelector('[data-cog-effort-options] .cog-effort-option[aria-selected="true"]');
                var tier = sel ? sel.getAttribute('data-value') : 'medium';
                _writeEffort(agent, tier).then(function (ok) {
                    if (!_scope(agent.id) && typeof window.showToast === 'function') {
                        window.showToast(ok ? 'Effort set to ' + _effortLabel(tier) : 'Failed to set effort', ok ? 'info' : 'error');
                    }
                });
            });
        }
    }

    // Thinking row (provider-shaped, honest-gated). Gemini renders the descriptor's
    // per-model thinkingLevel list (cap-parity computed availability server-side --
    // 3.1 Pro has no 'minimal' because cap.thinking_levels OMITS it; we never compute
    // that here). Anthropic renders the Extended-thinking toggle (the temp pin-seam
    // trigger). Pure sovereignty -- reads the agent's OWN stored value (fresh canonical).
    // Presentational sublabels for the Thinking-level combobox options (parallels the
    // effort dropdown's two-line option). NOT a level SOURCE -- cap.thinking_levels (the
    // server-computed descriptor) drives WHICH options render; a level absent from the
    // descriptor never appears even though it has copy here. This is NOT the banned client
    // availability constant (which the regression tripwire forbids by name): it maps a known
    // level to copy, it never decides availability (so 3.1 Pro still shows no 'minimal' --
    // the descriptor omits it). A level with no copy here still renders, just without a sublabel.
    function _thinkingSublabel(level) {
        switch (level) {
            case 'minimal': return 'fastest; least reasoning';
            case 'low': return 'light reasoning';
            case 'medium': return 'balanced default';
            case 'high': return 'deepest reasoning';
            default: return '';
        }
    }

    function _appendThinkingRow(rows, agent, cap) {
        if (!cap) return;
        if (cap.supports_thinking_config && Array.isArray(cap.thinking_levels) && cap.thinking_levels.length) {
            var levels = cap.thinking_levels;
            // Inject the shared cog-effort base styles (listbox layout + open/close visibility +
            // the selected ::after check). The effort row normally ensures these, but a Gemini
            // agent has NO effort row (no reasoning_effort), so the Thinking combobox must ensure
            // them itself or the dropdown can't open/close. Idempotent (styles-injector guards).
            if (window.CognitiveParams && window.CognitiveParams.ensureCogParamsStyles) {
                window.CognitiveParams.ensureCogParamsStyles();
            }
            var _storedLvl = agent.parameters && agent.parameters.thinking_level;
            // Stored-value-not-in-list guard (LA 2026-05-30): the backend validator accepts the full
            // {minimal..high} set (agent_manager.py:554), NOT per-model, so a 3.1 Pro agent can carry
            // "minimal" after a model switch. A naive || leaves NO <option> selected -> the combobox
            // shows the FIRST option while the stored value differs. Guard with indexOf.
            var curLevel = (_storedLvl && levels.indexOf(_storedLvl) !== -1)
                ? _storedLvl : (cap.thinking_level_default || levels[levels.length - 1]);
            // Reuse the effort combobox's hub assets (trigger + drop-UP listbox + meter rail +
            // colored labels) so the Thinking-level control is 1:1 with the Effort/GPT dropdown
            // (LA 2026-05-30). Descriptor-driven: the options ARE cap.thinking_levels (server-
            // computed) -- NOT renderEffortDropdown, which hardcodes low/med/high/MAX and would
            // both fabricate MAX and drop 'minimal' (the Q2 anti-pattern). The row carries the
            // mch-row-effort class too (see below) so the combobox inherits EVERY sealed
            // .mch-row-effort .cog-effort-* rule -- trigger, drop-UP, meter, colored labels --
            // 1:1 with Effort, with zero edits to those sealed rules (S1/S2a stay green).
            var optsHtml = levels.map(function (lv) {
                var sub = _thinkingSublabel(lv);
                return '<li class="cog-effort-option" role="option" data-value="' + _esc(lv) + '"' +
                           ' aria-selected="' + (lv === curLevel ? 'true' : 'false') + '" aria-disabled="false">' +
                           '<span class="cog-effort-option-label">' + _esc(lv.toUpperCase()) + '</span>' +
                           (sub ? '<span class="cog-effort-option-sublabel">' + _esc(sub) + '</span>' : '') +
                       '</li>';
            }).join('');
            var thinkRow = document.createElement('div');
            // mch-row-effort is added DELIBERATELY (not because this is an effort control): it
            // is the ancestor scope every sealed hub combobox rule keys on, so adding it makes
            // the Gemini Thinking-level combobox inherit that styling 1:1 (LA 2026-05-30) without
            // duplicating or editing those rules. mch-row-thinking carries the few deltas (the
            // 'minimal' meter rail Gemini Flash adds; effort never had it).
            thinkRow.className = 'mch-row mch-row-effort mch-row-thinking';
            thinkRow.innerHTML =
                '<label class="mch-row-label" for="mch-thinking-trigger">Thinking level</label>' +
                '<div class="mch-row-control">' +
                    '<div class="cog-effort-listbox" data-open="false">' +
                        '<button type="button" class="cog-effort-trigger" id="mch-thinking-trigger" role="combobox" aria-haspopup="listbox" aria-expanded="false" data-mch-thinking-trigger>' +
                            '<span class="cog-effort-trigger-label" data-mch-thinking-trigger-label>' + _esc(curLevel.toUpperCase()) + '</span>' +
                            '<i class="cog-effort-trigger-caret fa-solid fa-chevron-down" aria-hidden="true"></i>' +
                        '</button>' +
                        '<ul class="cog-effort-options" role="listbox" aria-label="Thinking level" data-mch-thinking-options>' + optsHtml + '</ul>' +
                    '</div>' +
                '</div>';
            rows.appendChild(thinkRow);
            _wireThinkingCombobox(thinkRow, agent);
        } else if (cap.supports_extended_thinking) {
            var extOn = !!(agent.parameters && agent.parameters.extended_thinking_enabled);
            var extRow = document.createElement('div');
            extRow.className = 'mch-row mch-row-thinking';
            extRow.innerHTML =
                '<label class="mch-row-label" for="mch-ext-thinking">Extended thinking</label>' +
                '<div class="mch-row-control"><input id="mch-ext-thinking" type="checkbox" class="mch-ext-toggle"' + (extOn ? ' checked' : '') + ' aria-label="Extended thinking"></div>';
            rows.appendChild(extRow);
            extRow.querySelector('.mch-ext-toggle').addEventListener('change', function (e) {
                _writeExtThinking(agent, !!e.target.checked).then(function (ok) {
                    if (ok && _container) _renderForActive();   // re-render so the temp pin-seam re-evaluates
                    if (!_scope(agent.id) && typeof window.showToast === 'function') {
                        window.showToast(ok ? (e.target.checked ? 'Extended thinking on' : 'Extended thinking off') : 'Failed to set extended thinking', ok ? 'info' : 'error');
                    }
                });
            });
        }
        // else: no thinking control (honest gate -- auto-reasoners / no-thinking models).
    }

    // Open/close/select wiring for the Thinking-level combobox. Mirrors cognitive-params'
    // wireEffortListbox (the proven pattern) but is hub-local + descriptor-agnostic: it sets
    // the trigger label from the chosen VALUE (so 'minimal' works -- wireEffortListbox maps
    // labels via EFFORT_TIERS, which lacks 'minimal' and forces 'max', so it cannot be reused
    // for thinking levels). Persists via _writeThinking. cognitive-params.js stays UNTOUCHED.
    function _wireThinkingCombobox(row, agent) {
        var listbox = row.querySelector('.cog-effort-listbox');
        var trigger = row.querySelector('[data-mch-thinking-trigger]');
        var triggerLabel = row.querySelector('[data-mch-thinking-trigger-label]');
        if (!listbox || !trigger) return;
        var close = function () { listbox.setAttribute('data-open', 'false'); trigger.setAttribute('aria-expanded', 'false'); };
        var open = function () { listbox.setAttribute('data-open', 'true'); trigger.setAttribute('aria-expanded', 'true'); };
        trigger.addEventListener('click', function (ev) {
            ev.preventDefault();
            if (listbox.getAttribute('data-open') === 'true') close(); else open();
        });
        document.addEventListener('click', function (ev) {
            var t = ev && ev.target;
            var inBox = listbox.contains && t && listbox.contains(t);
            var inTrigger = trigger.contains && t && trigger.contains(t);
            if (!inBox && !inTrigger) close();
        });
        var options = row.querySelectorAll('[data-mch-thinking-options] .cog-effort-option');
        Array.prototype.forEach.call(options, function (opt) {
            opt.addEventListener('click', function (ev) {
                ev.preventDefault();
                ev.stopPropagation();
                var value = opt.getAttribute('data-value');
                Array.prototype.forEach.call(options, function (o) { o.setAttribute('aria-selected', 'false'); });
                opt.setAttribute('aria-selected', 'true');
                if (triggerLabel) triggerLabel.textContent = String(value).toUpperCase();
                close();
                _writeThinking(agent, value).then(function (ok) {
                    if (!_scope(agent.id) && typeof window.showToast === 'function') {
                        window.showToast(ok ? 'Thinking level set to ' + value : 'Failed to set thinking level', ok ? 'info' : 'error');
                    }
                });
            });
        });
    }

    // Temperature row: a per-provider-bound slider + editable number (LA Q2), step 0.1,
    // clamped [0, provider-max]. PURE SOVEREIGNTY -- reads the agent's OWN stored temperature
    // (fresh canonical), persists only on user change, never carried across agents.
    function _appendTemperatureRow(rows, agent, cap) {
        // S2c-ii: honest-gate -- temperature_max null means temp is ignored (deepseek-reasoner);
        // hide the row entirely (same honest-gate principle as the thinking controls).
        if (!cap || cap.temperature_max == null) return;
        var tempMax = cap.temperature_max;   // the SINGLE source (server descriptor), not a client constant
        var tempVal = (agent.parameters && typeof agent.parameters.temperature === 'number')
            ? agent.parameters.temperature : 1.0;   // the agent's own stored temp (sovereign)
        var pinReason = _temperatureDisabledReason(agent, cap);   // S2c seam: '' in S2b
        var disabledAttr = pinReason ? ' disabled aria-disabled="true"' : '';
        var shownVal = pinReason ? 1.0 : tempVal;   // S2c pins to 1.0 when a reason is set
        // S2c-i pin presentation (LA smoke r3 2026-05-30): when pinned, the row must stay
        // SIZE-IDENTICAL to the unpinned row -- NO extra hint line (a hint inline widened the
        // panel in r1; on its own wrapped line it grew the panel height in r2; both read as the
        // "balloon"). The greyed + locked-to-1.0 controls ARE the visible signal; the reason is
        // conveyed with ZERO layout via a `title` tooltip on the control wrapper (the wrapper is
        // never `disabled`, so its tooltip always shows on hover) PLUS an enriched aria-label on
        // the inputs for screen readers. pinReason is the single source for all three.
        var titleAttr = pinReason ? ' title="' + _esc(pinReason) + '"' : '';
        var slLabel = pinReason ? 'Temperature slider (' + _esc(pinReason) + ')' : 'Temperature slider';
        var numLabel = pinReason ? 'Temperature value (' + _esc(pinReason) + ')' : 'Temperature value';
        var tempRow = document.createElement('div');
        tempRow.className = 'mch-row mch-row-temperature';
        tempRow.innerHTML =
            '<label class="mch-row-label" for="mch-temp-number">Temperature</label>' +
            '<div class="mch-row-control"' + titleAttr + '>' +
                '<input class="mch-temp-slider" type="range" min="0" max="' + tempMax + '" step="0.1" value="' + shownVal + '"' + disabledAttr + ' aria-label="' + slLabel + '">' +
                '<input id="mch-temp-number" class="mch-temp-number" type="number" min="0" max="' + tempMax + '" step="0.1" value="' + shownVal + '"' + disabledAttr + ' aria-label="' + numLabel + '">' +
            '</div>';
        rows.appendChild(tempRow);
        if (pinReason) return;   // disabled-render BUILT (consumes the reason); no wiring while pinned
        // LA Q2: slider + editable NUMBER, live-synced, step 0.1, clamped [0, tempMax].
        var slider = tempRow.querySelector('.mch-temp-slider');
        var num = tempRow.querySelector('.mch-temp-number');
        var commitTemp = function (v) {
            var t = parseFloat(v);
            if (isNaN(t)) return;
            t = Math.max(0, Math.min(tempMax, t));
            _writeTemperature(agent, t).then(function (ok) {
                if (!_scope(agent.id) && typeof window.showToast === 'function') {
                    window.showToast(ok ? 'Temperature set to ' + t : 'Failed to set temperature', ok ? 'info' : 'error');
                }
            });
        };
        slider.addEventListener('input', function () { num.value = slider.value; });
        num.addEventListener('input', function () {
            var t = Math.max(0, Math.min(tempMax, parseFloat(num.value) || 0));
            slider.value = t;
        });
        slider.addEventListener('change', function () { commitTemp(slider.value); });
        num.addEventListener('change', function () { commitTemp(num.value); });
    }

    // persona d1: Top-p, beside temperature and folded under More (a beginner leaves it), with
    // one line of help. Top-p follows the temperature axis (server/engine_rebuild/sampling.py:
    // a model whose resolved profile takes no temperature takes no top-p), so the row hides on
    // the same capability, never on a model-name list; the extended-thinking pin holds it too.
    function _appendTopPRow(rows, agent, cap) {
        if (!cap || cap.temperature_max == null) return;
        var stored = agent.parameters && typeof agent.parameters.top_p === 'number' ? agent.parameters.top_p : null;
        var pin = _temperatureDisabledReason(agent, cap);
        var more = document.createElement('details');
        more.className = 'mch-more';
        more.setAttribute('data-mch-more', '');
        if (stored !== null) more.open = true;   // a value set is never hidden
        more.innerHTML = '<summary class="mch-more-summary">More</summary>'
            + '<div class="mch-row mch-row-top-p">'
            + '<label class="mch-row-label" for="mch-top-p-number">Top-p</label>'
            + '<div class="mch-row-control"' + (pin ? ' title="' + _esc(pin) + '"' : '') + '>'
            + '<input class="mch-temp-slider mch-top-p-slider" type="range" min="0" max="1" step="0.05" aria-label="Top-p slider"'
            + (pin ? ' disabled' : '') + '>'
            + '<input id="mch-top-p-number" class="mch-temp-number mch-top-p-number" type="number" min="0" max="1" step="0.05"'
            + ' title="Empty: the model\'s own default"'
            + ' aria-label="Top-p value (empty: the model\'s own default)" aria-describedby="mch-top-p-help"' + (pin ? ' disabled' : '') + '>'
            + '<button type="button" class="mkp-btn mch-top-p-reset" data-mch-top-p-reset' + (stored === null || pin ? ' hidden' : '')
            + '>Default</button></div></div>'
            + '<p id="mch-top-p-help" class="mch-help" data-mch-top-p-help>' + _esc(TOP_P_HELP) + '</p>';
        rows.appendChild(more);
        var slider = more.querySelector('.mch-top-p-slider');
        var num = more.querySelector('.mch-top-p-number');
        slider.value = String(stored === null ? 1 : stored);
        num.value = stored === null ? '' : String(stored);
        num.placeholder = '--';   // the 48px value box: an empty box is the model's own default
        if (pin) return;
        var commit = function (v) {
            var t = parseFloat(v);
            if (isNaN(t)) return;
            var clamped = Math.max(0, Math.min(1, t));
            slider.value = String(clamped);
            num.value = String(clamped);
            _writeParam(agent, { top_p: clamped }).then(function (ok) {
                if (!_scope(agent.id) && typeof window.showToast === 'function') {
                    window.showToast(ok ? 'Top-p set to ' + clamped + (clamped !== t ? ' (it goes from 0 to 1)' : '')
                        : 'Failed to set top-p', ok ? 'info' : 'error');
                }
            });
        };
        slider.addEventListener('input', function () { num.value = slider.value; });
        slider.addEventListener('change', function () { commit(slider.value); });
        num.addEventListener('change', function () { commit(num.value); });
        more.querySelector('[data-mch-top-p-reset]').addEventListener('click', function () {
            _writeParam(agent, { top_p: null }).then(function (ok) { if (ok) _renderForActive(); });
        });
    }

    // Role row: a dropdown mirroring the Settings agent-card role <select>. PURE SOVEREIGNTY
    // -- bound to the agent's OWN stored role_id (fresh canonical). The role LIST is the
    // catalogue, GET /api/roles `library` (persona-c2b fix1: the same roles as Settings > Roles
    // and settings-ui.js roleListOptions). Options: Auto + Summarizer sentinels, No role
    // ('default'), each role.id -> role.name, and a pick in no list as "<id> (not found)".
    function _appendRoleRow(rows, agent) {
        fetch('/api/roles')
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                if (!rows || !rows.isConnected) return;   // active agent may have switched mid-fetch
                var roleList = (data && Array.isArray(data.library)) ? data.library : [];
                var agentRoleId = agent.role_id || 'default';
                var isSummarizer = agent.is_summarizer === true;
                var isAutoRole = !isSummarizer && agent.parameters && agent.parameters.role_selection_mode === 'auto';
                var opts =
                    '<option value="__auto__"' + (isAutoRole ? ' selected' : '') + '>Auto (Dynamic)</option>' +
                    '<option value="__summarizer__"' + (isSummarizer ? ' selected' : '') + '>Summarizer</option>';
                var cur = (isAutoRole || isSummarizer) ? null : (agentRoleId === 'raw_mode' ? 'default' : agentRoleId);
                var listed = false;
                opts += '<option value="default"' + (cur === 'default' ? ' selected' : '') + '>No role</option>';
                for (var i = 0; i < roleList.length; i++) {
                    var role = roleList[i];
                    if (role.id === cur) listed = true;
                    opts += '<option value="' + _esc(role.id) + '"' + (role.id === cur ? ' selected' : '') + '>'
                        + _esc(role.name || role.id) + '</option>';
                }
                if (cur && cur !== 'default' && !listed) {
                    opts += '<option value="' + _esc(cur) + '" selected>' + _esc(cur + ' (not found)') + '</option>';
                }
                var roleRow = document.createElement('div');
                roleRow.className = 'mch-row mch-row-role';
                roleRow.innerHTML =
                    '<label class="mch-row-label" for="mch-role-select">Role</label>' +
                    '<div class="mch-row-control">' +
                        '<select id="mch-role-select" class="mch-role-select" aria-label="Personality role">' + opts + '</select>' +
                    '</div>';
                rows.appendChild(roleRow);
                var select = roleRow.querySelector('.mch-role-select');
                // updateAgentRole owns its own toast (schema-mirror reuse) -- no double-toast here.
                select.addEventListener('change', function () { _writeRole(agent, select.value); });
            })
            .catch(function () { /* best-effort: effort + temperature already rendered */ });
    }

    // Canonical per-agent effort writer. Merges client-side so we never drop
    // the agent's other parameters. `agent.parameters` here is FRESH (fetched
    // at render time), so the merge spreads canonical siblings -- no stale-resurrect race.
    function _writeEffort(agent, tier) {
        var P = _scope(agent.id);
        if (P) return _writeChat(P, agent, 'reasoning_effort', tier);
        var mergedParams = {};
        if (agent.parameters) {
            for (var k in agent.parameters) {
                if (Object.prototype.hasOwnProperty.call(agent.parameters, k)) mergedParams[k] = agent.parameters[k];
            }
        }
        mergedParams.reasoning_effort = tier;
        return fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update', agent_id: agent.id, agent: { parameters: mergedParams } })
        }).then(function (r) {
            if (r.ok) {
                // source tag lets our own listener skip the self-echo re-render.
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                    { detail: { agentId: agent.id, source: _SOURCE } }));
            }
            return r.ok;
        }).catch(function () { return false; });
    }

    // Per-agent temperature writer. Mirrors _writeEffort EXACTLY: client-side merge of the
    // FRESH canonical parameters (so no sibling param is dropped + no stale-resurrect race),
    // the same `update` action under `parameters`, the same source-tagged roster-updated
    // bridge. temperature is a parameter (under `parameters`), distinct from role_id (top-level).
    function _writeTemperature(agent, temp) {
        var P = _scope(agent.id);
        if (P) return _writeChat(P, agent, 'temperature', temp);
        var mergedParams = {};
        if (agent.parameters) {
            for (var k in agent.parameters) {
                if (Object.prototype.hasOwnProperty.call(agent.parameters, k)) mergedParams[k] = agent.parameters[k];
            }
        }
        mergedParams.temperature = temp;
        return fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update', agent_id: agent.id, agent: { parameters: mergedParams } })
        }).then(function (r) {
            if (r.ok) {
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                    { detail: { agentId: agent.id, source: _SOURCE } }));
            }
            return r.ok;
        }).catch(function () { return false; });
    }

    function _writeThinking(agent, level) { return _writeParam(agent, { thinking_level: level }); }
    function _writeExtThinking(agent, enabled) { return _writeParam(agent, { extended_thinking_enabled: enabled }); }
    // Generic per-agent parameter writer for S2c-i's NEW controls. Mirrors the sealed
    // _writeEffort/_writeTemperature merge+bridge pattern (fresh canonical merge so no
    // sibling param drops + no stale-resurrect race; source-tagged roster-updated bridge).
    // NOTE (Condition c): the sealed effort/temp writers are intentionally NOT refactored
    // to delegate here -- touching sealed code = regression risk; the mild dup is logged
    // as a CQ backlog DRY pass, not done in this slice.
    function _writeParam(agent, patch) {
        var P = _scope(agent.id);
        if (P) { var key = Object.keys(patch)[0]; return _writeChat(P, agent, key, patch[key]); }
        var mergedParams = {};
        if (agent.parameters) {
            for (var k in agent.parameters) {
                if (Object.prototype.hasOwnProperty.call(agent.parameters, k)) mergedParams[k] = agent.parameters[k];
            }
        }
        for (var pk in patch) { if (Object.prototype.hasOwnProperty.call(patch, pk)) mergedParams[pk] = patch[pk]; }
        return fetch('/api/agents/manage', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update', agent_id: agent.id, agent: { parameters: mergedParams } })
        }).then(function (r) {
            if (r.ok) {
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                    { detail: { agentId: agent.id, source: _SOURCE } }));
            }
            return r.ok;
        }).catch(function () { return false; });
    }

    // Thin wrapper over the CANONICAL role writer (schema-mirror; reuse, don't re-impl).
    // window.updateAgentRole (settings-ui.js:299, exposed :531) sends the exact
    // {action:'update_role', agent_id, role_id, origin:'ide'} body -- re-implementing it
    // risks dropping origin:'ide' (the save-time schema-divergence class). We REUSE it, then
    // fire the cross-surface bridge ourselves: verified that updateAgentRole does NOT emit
    // hyperrelay:roster-updated, so the Settings modal would not repaint without this dispatch.
    function _writeRole(agent, roleId) {
        if (typeof window.updateAgentRole !== 'function') return Promise.resolve(false);
        return Promise.resolve(window.updateAgentRole(agent.id, roleId)).then(function () {
            document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                { detail: { agentId: agent.id, source: _SOURCE } }));
            return true;
        }).catch(function () { return false; });
    }

    /* persona d1 -- This chat. The open make-up panel in its This chat scope, for this model,
     * holding this container (the chat chip's popover, or the phone's Model sheet), else null. */
    function _scope(agentId) {
        var MP = window.MakeupPanel;
        var P = MP && typeof MP.current === 'function' ? MP.current() : null;
        if (!P || P.scope !== 'chat' || !P.chat || P.agentId !== agentId || !_container || !P.root) return null;
        var host = P.root.parentNode;
        return (P.root.contains(_container) || (host && host.contains(_container))) ? P : null;
    }
    function _readChat(P, agentId) {
        return fetch('/api/chat-model-choice?chat=' + encodeURIComponent(P.chat))
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) { _keepEntry(d && d.choices, agentId); })
            .catch(function () { _keepEntry(null, agentId); });
    }
    function _keepEntry(choices, agentId) {
        var e = (choices && choices[agentId]) || {};
        _chatEntry = { params: e.params || {}, effort: e.effort || '' };
    }
    /* The model as this chat sees it: the profile's values with this chat's own laid over. */
    function _shown(agent) {
        var e = _chatEntry || { params: {}, effort: '' };
        var params = Object.assign({}, agent.parameters || {}, e.params);
        if (e.effort) params.reasoning_effort = e.effort;
        return Object.assign({}, agent, { parameters: params });
    }
    function _said(key, value) {
        if (value === null) return _LABELS[key] + ' back to the default';
        if (typeof value === 'boolean') return _LABELS[key] + (value ? ' on' : ' off');
        return _LABELS[key] + ' ' + value;
    }
    function _chatBody(key, value) {
        if (key === 'reasoning_effort') return { effort: value || '' };
        var params = {};
        params[key] = value;
        return { params: params };
    }
    function _postChat(P, agentId, body) {
        var cmc = window.ChatModelChoice;
        if (!cmc || typeof cmc.postMakeup !== 'function') return Promise.resolve(false);
        return cmc.postMakeup(P.chat, agentId, body).then(function (r) {
            if (!r || !r.ok) return false;
            _keepEntry(r.choices, agentId);
            if ('effort' in body && typeof cmc.setEffort === 'function') {
                cmc.setEffort(P.chat, agentId, body.effort, { localOnly: true });   // the send path's effort
            }
            if (typeof P.reloadView === 'function') P.reloadView();   // the top line and the chip's dot
            return true;
        });
    }
    /* One control's save in This chat: the chat's entry, never the profile; Undo puts the
     * chat's own value back (or clears it); a refused save puts the row back, with words. */
    function _writeChat(P, agent, key, value) {
        var e = _chatEntry || { params: {}, effort: '' };
        var had = key === 'reasoning_effort' ? (e.effort || '')
            : (Object.prototype.hasOwnProperty.call(e.params, key) ? e.params[key] : null);
        return _postChat(P, agent.id, _chatBody(key, value)).then(function (ok) {
            if (!ok) {
                _chatError = _LABELS[key] + ' could not be saved for this chat just now, so it is back as it was. Try again.';
                _renderForActive();
                return false;
            }
            if (value === null) _renderForActive();
            if (typeof P.toast === 'function') {
                P.toast(_said(key, value) + ' in this chat only.', function () {
                    return _postChat(P, agent.id, _chatBody(key, had)).then(function (back) {
                        _renderForActive();
                        return { ok: back };
                    });
                });
            }
            return true;
        });
    }
    /* phone-model-sheet.js's own rows (the phone Model sheet) save the same way. */
    function _writeScoped(agent, patch) {
        var P = _scope(agent.id);
        if (!P) return null;
        var key = Object.keys(patch)[0];
        return _writeChat(P, agent, key, patch[key]);
    }
    function _shownAgent(agent) {
        var P = _scope(agent.id);
        return P ? _readChat(P, agent.id).then(function () { return _shown(agent); }) : Promise.resolve(agent);
    }

    function _esc(v) {
        return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    // Re-render when the target LLM switches (effort follows the active target),
    // and when roster changes ELSEWHERE (e.g. a settings-side write) -- repaint
    // from canonical. Skip our own writes (already reflected on screen) to avoid
    // a redundant re-fetch (Minor 1).
    window.addEventListener('activeAgentChanged', function () { if (_container) _renderForActive(); });
    // persona d1: the panel's scope switched, or this chat's own settings were reset or saved
    document.addEventListener('hr:makeupScopeChanged', function () { if (_container) _renderForActive(); });
    document.addEventListener('hyperrelay:roster-updated', function (e) {
        if (e && e.detail && e.detail.source === _SOURCE) return;  // self-echo skip
        if (_container) _renderForActive();
    });

    // S2c-ii: expose the SINGLE pin rule so the shared Settings temperature-control module
    // reuses it (anti-drift, LA 2026-05-30) instead of replicating the anthropic+ext-thinking
    // -> 1.0 rule + its reason string. mount stays the only behavioral entry point.
    window.LlmControlsSection = { mount: mount, temperatureDisabledReason: _temperatureDisabledReason,
        writeScoped: _writeScoped, shownAgent: _shownAgent };
})();
