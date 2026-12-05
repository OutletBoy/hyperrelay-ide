// js/ui/mode-control-hub.js
// Sprint 12.7 S1 -- unified Mode Control Hub panel. Supersedes the K5
// interaction-mode-dropdown.js (deleted in this slice). Ports K5's proven
// open/close, above-button positioning, and keyboard nav; adds a second
// section (the per-LLM zone) below the chat-scoped mode list.

(function () {
    'use strict';

    var _panel = null, _open = false, _focusedIndex = -1, _btn = null;

    function _ensurePanel() {
        if (_panel) return _panel;
        _panel = document.createElement('div');
        _panel.id = 'mode-control-hub';
        _panel.className = 'mch-panel';
        _panel.setAttribute('role', 'dialog');
        _panel.setAttribute('aria-label', 'Mode and model controls');
        _panel.hidden = true;
        document.body.appendChild(_panel);
        return _panel;
    }

    function _modeItems() {
        return _panel ? _panel.querySelectorAll('.mch-mode-item') : [];
    }

    function _render() {
        var panel = _ensurePanel();
        var current = window.interactionMode;
        var modeListHtml = (window.ModeCatalogue && typeof window.ModeCatalogue.renderModeList === 'function')
            ? window.ModeCatalogue.renderModeList(current) : '';
        panel.innerHTML =
            '<div class="mch-section mch-section-mode">' +
                '<div class="mch-section-head">Mode</div>' +
                '<div class="mch-mode-list" role="listbox" aria-label="Interaction mode">' +
                    modeListHtml +
                '</div>' +
            '</div>' +
            '<div class="mch-divider" role="separator"></div>' +
            '<div class="mch-section mch-section-llm" id="mch-llm-section"></div>';
        // Mount the per-LLM section into its slot (effort row in S1).
        if (window.LlmControlsSection && typeof window.LlmControlsSection.mount === 'function') {
            window.LlmControlsSection.mount(panel.querySelector('#mch-llm-section'));
        }
    }

    function _positionPanel() {
        if (!_btn || !_panel) return;
        var rect = _btn.getBoundingClientRect();
        _panel.style.position = 'fixed';
        // Open ABOVE the button (ported from K5 _positionPanel).
        _panel.style.bottom = (window.innerHeight - rect.top + 4) + 'px';
        _panel.style.left = rect.left + 'px';
        _panel.style.minWidth = rect.width + 'px';
    }

    function _highlightFocused() {
        var items = _modeItems();
        for (var i = 0; i < items.length; i++) {
            if (i === _focusedIndex) items[i].classList.add('focused');
            else items[i].classList.remove('focused');
        }
    }

    function open() {
        if (_open) return;
        _btn = document.getElementById('mode-select');
        if (!_btn) return;
        _render();
        _positionPanel();
        _ensurePanel().hidden = false;
        _open = true;
        _btn.setAttribute('aria-expanded', 'true');
        // Focus the active mode row, else first (ported from K5).
        var modes = (window.ModeCatalogue && window.ModeCatalogue.getModes) ? window.ModeCatalogue.getModes() : [];
        _focusedIndex = 0;
        for (var i = 0; i < modes.length; i++) {
            if (modes[i].id === window.interactionMode) { _focusedIndex = i; break; }
        }
        _highlightFocused();
        document.addEventListener('mousedown', _onDocMouseDown, true);
        document.addEventListener('keydown', _onKeydown, true);
    }

    function close() {
        if (!_open) return;
        if (_panel) _panel.hidden = true;
        _open = false;
        _focusedIndex = -1;
        if (_btn) _btn.setAttribute('aria-expanded', 'false');
        document.removeEventListener('mousedown', _onDocMouseDown, true);
        document.removeEventListener('keydown', _onKeydown, true);
    }

    function _commitMode(modeId) {
        // Close FIRST so any confirm dialog overlays the closed panel (K5 lifecycle).
        close();
        if (typeof window.setInteractionMode === 'function') window.setInteractionMode(modeId);
    }

    function _onDocMouseDown(e) {
        if (!_open) return;
        if (_panel && _panel.contains(e.target)) {
            var item = e.target.closest ? e.target.closest('.mch-mode-item') : null;
            if (item) {
                e.preventDefault();
                var id = item.getAttribute('data-mode-id');
                if (id) _commitMode(id);
            }
            return; // clicks on per-LLM controls handled by that section
        }
        if (_btn && _btn.contains(e.target)) return; // button toggles itself
        close();
    }

    function _onKeydown(e) {
        if (!_open) return;
        var items = _modeItems();
        var n = items.length;
        if (e.key === 'Escape') { e.preventDefault(); close(); }
        else if (e.key === 'ArrowDown') { e.preventDefault(); _focusedIndex = (_focusedIndex + 1) % n; _highlightFocused(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); _focusedIndex = (_focusedIndex - 1 + n) % n; _highlightFocused(); }
        else if (e.key === 'Enter' || e.key === ' ') {
            // Only commit when focus is on a mode row; let Tab/form controls in the
            // per-LLM section handle their own keys.
            if (_focusedIndex >= 0 && _focusedIndex < n) {
                e.preventDefault();
                var id = items[_focusedIndex].getAttribute('data-mode-id');
                if (id) _commitMode(id);
            }
        }
    }

    function _onButtonClick(e) { e.preventDefault(); if (_open) close(); else open(); }

    function _wire() {
        var btn = document.getElementById('mode-select');
        if (!btn) return;
        _btn = btn;
        btn.addEventListener('click', _onButtonClick);
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _wire);
    else _wire();

    window.ModeControlHub = { open: open, close: close, render: _render };
})();
