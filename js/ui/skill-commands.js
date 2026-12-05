/**
 * Skill Ecosystem: Slash Command Autocomplete + Status Badges
 *
 * Self-contained IIFE module. Exposes window.SkillCommands with:
 * - init(inputSelector)   — Attach / listener to chat input
 * - destroy()             — Teardown
 * - refreshStatus()       — Fetch and render eligibility badges in Skills tab
 *
 * Fetches /api/skills/commands on "/" keystroke, shows dropdown.
 * Fetches /api/skills/status for eligibility badges in Customizations > Skills.
 */
(function () {
    'use strict';

    // ════════════════════════════════════════════════════════════════
    // STATE
    // ════════════════════════════════════════════════════════════════
    let _inputEl = null;
    let _dropdownEl = null;
    let _commands = [];
    let _selectedIndex = -1;
    let _visible = false;
    let _fetchController = null;
    let _debounceTimer = null;

    const DEBOUNCE_MS = 150;
    const MAX_RESULTS = 8;

    // ════════════════════════════════════════════════════════════════
    // CSS (auto-injected)
    // ════════════════════════════════════════════════════════════════
    const STYLE_ID = 'skill-commands-style';
    function _injectStyles() {
        if (document.getElementById(STYLE_ID)) return;
        const style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = `
            #sc-dropdown {
                position: absolute;
                bottom: 100%;
                left: 0;
                right: 0;
                max-height: 320px;
                overflow-y: auto;
                background: #1e1e2e;
                border: 1px solid #3f3f46;
                border-radius: 8px;
                margin-bottom: 4px;
                z-index: 9999;
                box-shadow: 0 -4px 16px rgba(0,0,0,0.4);
                display: none;
            }
            #sc-dropdown.sc-visible { display: block; }
            .sc-item {
                display: flex;
                align-items: center;
                gap: 8px;
                padding: 8px 12px;
                cursor: pointer;
                transition: background 0.1s;
                border-bottom: 1px solid #27272a;
            }
            .sc-item:last-child { border-bottom: none; }
            .sc-item:hover, .sc-item.sc-active {
                background: #2d2d3f;
            }
            .sc-item-emoji { font-size: 16px; width: 24px; text-align: center; flex-shrink: 0; }
            .sc-item-name { font-weight: 600; color: #e4e4e7; font-size: 13px; }
            .sc-item-desc { color: #71717a; font-size: 12px; margin-left: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
            .sc-item-slash { color: #a78bfa; font-weight: 700; }
            .sc-header {
                padding: 6px 12px;
                font-size: 11px;
                color: #71717a;
                text-transform: uppercase;
                letter-spacing: 0.5px;
                border-bottom: 1px solid #27272a;
            }
            .sc-badge {
                display: inline-flex;
                align-items: center;
                gap: 3px;
                padding: 1px 6px;
                border-radius: 4px;
                font-size: 11px;
                font-weight: 600;
                white-space: nowrap;
            }
            .sc-badge-active { background: #064e3b; color: #6ee7b7; }
            .sc-badge-degraded { background: #78350f; color: #fbbf24; }
            .sc-badge-blocked { background: #7f1d1d; color: #fca5a5; }
            .sc-badge-ineligible { background: #3f3f46; color: #a1a1aa; }
            .sc-install-btn {
                margin-left: 6px;
                padding: 2px 8px;
                border-radius: 4px;
                font-size: 11px;
                font-weight: 600;
                background: #4f46e5;
                color: #e0e7ff;
                border: none;
                cursor: pointer;
                transition: background 0.15s;
            }
            .sc-install-btn:hover { background: #6366f1; }
        `;
        document.head.appendChild(style);
    }

    // ════════════════════════════════════════════════════════════════
    // DROPDOWN
    // ════════════════════════════════════════════════════════════════
    function _createDropdown() {
        if (_dropdownEl) return;
        const wrapper = _inputEl.closest('.relative') || _inputEl.parentElement;
        _dropdownEl = document.createElement('div');
        _dropdownEl.id = 'sc-dropdown';
        wrapper.style.position = 'relative';
        wrapper.insertBefore(_dropdownEl, _inputEl);
    }

    function _show(items) {
        if (!_dropdownEl || items.length === 0) { _hide(); return; }
        _commands = items.slice(0, MAX_RESULTS);
        _selectedIndex = 0;
        _render();
        _dropdownEl.classList.add('sc-visible');
        _visible = true;
    }

    function _hide() {
        if (_dropdownEl) _dropdownEl.classList.remove('sc-visible');
        _visible = false;
        _selectedIndex = -1;
        _commands = [];
    }

    function _render() {
        if (!_dropdownEl) return;
        let html = '';
        let currentSection = null;
        _commands.forEach(function (cmd, i) {
            // Sprint 12.7 K4: emit a section header when the section changes.
            // System commands carry _section='System'; project skills carry
            // _section='Skill Commands'.  See spec §3.1.
            if (cmd._section && cmd._section !== currentSection) {
                html += '<div class="sc-header">' + _escHtml(cmd._section) + '</div>';
                currentSection = cmd._section;
            } else if (!cmd._section && currentSection !== 'Skill Commands') {
                // Backwards-compat: pre-K4 callers passing commands without
                // _section get the original 'Skill Commands' header.
                html += '<div class="sc-header">Skill Commands</div>';
                currentSection = 'Skill Commands';
            }
            var active = i === _selectedIndex ? ' sc-active' : '';
            var emoji = cmd.emoji || '⚡';
            var desc = cmd.description || '';
            html += '<div class="sc-item' + active + '" data-index="' + i + '">'
                + '<span class="sc-item-emoji">' + emoji + '</span>'
                + '<span class="sc-item-slash">/' + _escHtml(cmd.name) + '</span>'
                + '<span class="sc-item-desc">' + _escHtml(desc) + '</span>'
                + '</div>';
        });
        _dropdownEl.innerHTML = html;

        // Click handlers
        _dropdownEl.querySelectorAll('.sc-item').forEach(function (el) {
            el.addEventListener('mousedown', function (e) {
                e.preventDefault();
                var idx = parseInt(el.dataset.index, 10);
                _selectItem(idx);
            });
        });
    }

    function _selectItem(index) {
        if (index < 0 || index >= _commands.length) return;
        var cmd = _commands[index];

        // Sprint 12.7 K4: system commands fire their `action` callback
        // immediately (clearing the input first since the user is done
        // typing); project skills insert the slash-prefixed name for the
        // user to continue typing context (current behavior preserved).
        // See spec §3.3 single-entry-point dispatch.
        if (typeof cmd.action === 'function') {
            _inputEl.value = '';
            cmd.action();
        } else {
            // Project skill: insert /commandname + space for further typing.
            var val = _inputEl.value;
            var slashIdx = val.lastIndexOf('/');
            _inputEl.value = val.substring(0, slashIdx) + '/' + cmd.name + ' ';
        }
        _inputEl.focus();
        _hide();
    }

    // ════════════════════════════════════════════════════════════════
    // FETCH
    // ════════════════════════════════════════════════════════════════
    function _fetchCommands(query) {
        if (_fetchController) _fetchController.abort();
        _fetchController = new AbortController();

        // Sprint 12.7 K4: prepend client-side system commands (no fetch needed).
        // See docs/superpowers/specs/2026-05-22-k4-compact-chip-design.md §3.1.
        const systemRaw = (window.SystemCommands && typeof window.SystemCommands.getSystemCommands === 'function')
            ? window.SystemCommands.getSystemCommands()
            : [];
        const q = query.toLowerCase();
        const filteredSystem = systemRaw.filter(function (c) {
            return c.name.toLowerCase().includes(q)
                || (c.desc || '').toLowerCase().includes(q);
        }).map(function (c) {
            return {
                name: c.name,
                description: c.desc,    // Normalize: registry uses `desc`, dropdown reads `description`.
                action: c.action,
                _section: 'System',
                emoji: '⚙'              // Distinct from skills' default ⚡ for visual differentiation.
            };
        });

        fetch('/api/skills/commands', { signal: _fetchController.signal })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                let filteredSkills = [];
                if (data.ok && data.commands) {
                    filteredSkills = data.commands.filter(function (c) {
                        return c.name.toLowerCase().includes(q)
                            || (c.description || '').toLowerCase().includes(q);
                    }).map(function (c) {
                        c._section = 'Skill Commands';
                        return c;
                    });
                }
                const merged = filteredSystem.concat(filteredSkills);
                if (merged.length === 0) { _hide(); return; }
                _show(merged);
            })
            .catch(function (err) {
                if (err.name === 'AbortError') return;
                console.warn('[SkillCommands] fetch error:', err);
                // Sprint 12.7 K4: on fetch failure, still surface system commands
                // (they don't depend on the API endpoint).
                if (filteredSystem.length > 0) {
                    _show(filteredSystem);
                } else {
                    _hide();
                }
            });
    }

    // ════════════════════════════════════════════════════════════════
    // INPUT HANDLER
    // ════════════════════════════════════════════════════════════════
    function _onInput(e) {
        const val = _inputEl.value;
        // Detect /command pattern at start of input or after any whitespace
        const match = val.match(/(?:^|\s)\/([\w-]*)$/);
        if (!match) { _hide(); return; }

        const query = match[1];
        clearTimeout(_debounceTimer);
        _debounceTimer = setTimeout(function () { _fetchCommands(query); }, DEBOUNCE_MS);
    }

    function _onKeydown(e) {
        if (!_visible) return;

        if (e.key === 'ArrowDown') {
            e.preventDefault();
            _selectedIndex = Math.min(_selectedIndex + 1, _commands.length - 1);
            _render();
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            _selectedIndex = Math.max(_selectedIndex - 1, 0);
            _render();
        } else if (e.key === 'Enter' && _selectedIndex >= 0) {
            e.preventDefault();
            e.stopPropagation();
            _selectItem(_selectedIndex);
        } else if (e.key === 'Escape') {
            e.preventDefault();
            _hide();
        } else if (e.key === 'Tab' && _selectedIndex >= 0) {
            e.preventDefault();
            _selectItem(_selectedIndex);
        }
    }

    function _onBlur() {
        // Delay hide to allow mousedown on dropdown items
        setTimeout(_hide, 200);
    }

    // ════════════════════════════════════════════════════════════════
    // STATUS BADGES
    // ════════════════════════════════════════════════════════════════
    function refreshStatus() {
        fetch('/api/skills/status')
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (!data.ok || !data.skills) return;
                _renderStatusBadges(data.skills);
            })
            .catch(function (err) {
                console.warn('[SkillCommands] status fetch error:', err);
            });
    }

    function _renderStatusBadges(skills) {
        // Find all skill cards in the Skills tab and inject badges
        const skillCards = document.querySelectorAll('[data-skill-id]');
        const statusMap = {};
        skills.forEach(function (s) { statusMap[s.id] = s; });

        skillCards.forEach(function (card) {
            const skillId = card.dataset.skillId;
            const status = statusMap[skillId];
            if (!status) return;

            // Remove existing badge
            const existing = card.querySelector('.sc-badge');
            if (existing) existing.remove();

            // Create badge
            const badge = document.createElement('span');
            if (!status.eligible) {
                badge.className = 'sc-badge sc-badge-blocked';
                badge.innerHTML = '❌ Blocked';
            } else if (status.activation === 'degraded') {
                badge.className = 'sc-badge sc-badge-degraded';
                badge.innerHTML = '⚠️ Degraded';
            } else if (status.activation === 'blocked') {
                badge.className = 'sc-badge sc-badge-blocked';
                badge.innerHTML = '❌ Blocked';
            } else if (status.enabled) {
                badge.className = 'sc-badge sc-badge-active';
                badge.innerHTML = '✅ Active';
            } else {
                badge.className = 'sc-badge sc-badge-ineligible';
                badge.innerHTML = '○ Disabled';
            }

            // Insert badge after skill name
            const nameEl = card.querySelector('.skill-name, .font-bold, h3, h4');
            if (nameEl) {
                nameEl.parentElement.insertBefore(badge, nameEl.nextSibling);
            } else {
                card.appendChild(badge);
            }

            // Add install button for blocked skills
            if (!status.eligible && status.reason && status.reason !== 'Disabled by user') {
                const existingBtn = card.querySelector('.sc-install-btn');
                if (!existingBtn) {
                    const btn = document.createElement('button');
                    btn.className = 'sc-install-btn';
                    btn.textContent = 'Install';
                    btn.onclick = function () { _installDependency(skillId, btn); };
                    badge.parentElement.appendChild(btn);
                }
            }
        });
    }

    function _installDependency(skillId, btn) {
        btn.disabled = true;
        btn.textContent = 'Installing...';
        fetch('/api/skills/install', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skill_id: skillId }),
        })
            .then(function (r) { return r.json(); })
            .then(function (data) {
                if (data.ok) {
                    btn.textContent = '✓ Installed';
                    btn.style.background = '#065f46';
                    if (typeof window.showToast === 'function') window.showToast('Dependency installed', 'success');
                    // Refresh status after install
                    setTimeout(refreshStatus, 1000);
                } else {
                    btn.textContent = 'Failed';
                    btn.style.background = '#7f1d1d';
                    if (typeof window.showToast === 'function') window.showToast('Install failed: ' + (data.error || 'unknown'), 'error');
                }
            })
            .catch(function (err) {
                btn.textContent = 'Error';
                btn.style.background = '#7f1d1d';
                console.error('[SkillCommands] install error:', err);
            })
            .finally(function () {
                btn.disabled = false;
            });
    }

    // ════════════════════════════════════════════════════════════════
    // UTILS
    // ════════════════════════════════════════════════════════════════
    function _escHtml(str) {
        var d = document.createElement('div');
        d.textContent = str || '';
        return d.innerHTML;
    }

    // ════════════════════════════════════════════════════════════════
    // PUBLIC API
    // ════════════════════════════════════════════════════════════════
    function init(inputSelector) {
        _injectStyles();
        _inputEl = document.querySelector(inputSelector);
        if (!_inputEl) {
            console.warn('[SkillCommands] Input not found:', inputSelector);
            return;
        }
        _createDropdown();
        _inputEl.addEventListener('input', _onInput);
        _inputEl.addEventListener('keydown', _onKeydown, true);
        _inputEl.addEventListener('blur', _onBlur);
        console.log('[SkillCommands] Initialized on', inputSelector);
    }

    function destroy() {
        if (_inputEl) {
            _inputEl.removeEventListener('input', _onInput);
            _inputEl.removeEventListener('keydown', _onKeydown, true);
            _inputEl.removeEventListener('blur', _onBlur);
        }
        if (_dropdownEl && _dropdownEl.parentElement) {
            _dropdownEl.parentElement.removeChild(_dropdownEl);
        }
        _dropdownEl = null;
        _inputEl = null;
        _commands = [];
        _visible = false;
        var styleEl = document.getElementById(STYLE_ID);
        if (styleEl) styleEl.remove();
    }

    // Expose
    window.SkillCommands = {
        init: init,
        destroy: destroy,
        refreshStatus: refreshStatus,
    };
})();
