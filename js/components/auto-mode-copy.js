// js/components/auto-mode-copy.js
// Single source of truth for Auto mode copy (B5 + B6, ADR-177).
//
// Used by:
//   * B5: the one-time in-page dialog when switching to Auto mode
//         (replaces native confirm() in js/services/interaction-mode.js,
//         keeping the same localStorage key 'hyperrelay_auto_mode_ack').
//   * B6: the "Auto mode" section on Settings -> Behaviour & permissions
//         (mounted through js/components/settings-tabs/security-tab.js for
//         both live desktop/phone Settings and legacy SecurityTab).
//
// Classic IIFE global (window.HRAutoModeCopy), loaded in index.html BEFORE
// security-tab.js and app.js so both consumers read one source of words.
(function () {
    'use strict';

    var STORAGE_KEY = 'hyperrelay_auto_mode_ack';
    var TITLE = 'Auto mode';
    var EYEBROW = 'Auto mode';
    var DIALOG_TITLE = 'Turn on Auto mode?';
    var INTRO = 'Auto mode runs everyday project work on its own and checks everything else with a safety reviewer.';
    var POINTS = Object.freeze([
        'Reading and editing inside the project run at once.',
        'Everything else goes to a safety reviewer that sees your request.',
        'A blocked action is listed under Blocked where you can allow it once.',
        'Three blocks in a row or twenty in a chat pause auto and ask you.',
        'Some actions are always refused or always asked about.'
    ]);
    var RETRY_SENTENCE = 'The blocked action was allowed once (see Blocked). Try it again.';
    var PAUSE_HEADING = 'Auto mode is paused';
    var PAUSE_SUBTITLE = 'Answering this card resumes auto mode.';
    // L9: exactly the categories the server records (a3_verdict_application.py: the
    // reviewer's "card" and "refuse_recommend" verdicts; auto_blocked.record_block's
    // default "reviewer_block"); tests/test_realauto_b.py checks the set at source.
    // An unknown category shows its raw word.
    var CATEGORY_LABELS = Object.freeze({
        card: 'the reviewer wanted your OK',
        refuse_recommend: 'the reviewer judged it risky',
        reviewer_block: 'blocked by the reviewer'
    });
    var CANCEL_LABEL = 'Cancel';
    var CONFIRM_LABEL = 'Turn on Auto mode';

    function categoryLabel(raw) {
        var key = String(raw || '').trim();
        if (!key) return '';
        if (Object.prototype.hasOwnProperty.call(CATEGORY_LABELS, key)) {
            return CATEGORY_LABELS[key];
        }
        return key;
    }

    var _overlay = null;
    var _lastFocused = null;
    var _onKeydown = null;

    function _el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text != null) node.textContent = text;
        return node;
    }

    function _mountRoot() {
        return document.getElementById('bypass-consent-root') || document.body;
    }

    function _teardown() {
        if (_onKeydown) {
            document.removeEventListener('keydown', _onKeydown, true);
            _onKeydown = null;
        }
        if (_overlay && _overlay.parentNode) {
            _overlay.parentNode.removeChild(_overlay);
        }
        _overlay = null;
        if (_lastFocused && typeof _lastFocused.focus === 'function') {
            try { _lastFocused.focus(); } catch (_) { /* trigger gone */ }
        }
        _lastFocused = null;
    }

    /**
     * Open the one-time Auto mode explainer dialog (B5).
     * Shaped like bypass-consent-modal.js with calm amber caution chrome,
     * Escape/backdrop/Cancel dismiss, and a Tab focus trap.
     *
     * @param {object} [opts] -- optional { onConfirm, onCancel }
     * @returns {Promise<boolean>} resolves true on Confirm, false on Cancel/dismiss.
     */
    function openAutoDialog(opts) {
        opts = opts || {};
        var onConfirm = typeof opts.onConfirm === 'function' ? opts.onConfirm : function () {};
        var onCancel = typeof opts.onCancel === 'function' ? opts.onCancel : function () {};

        if (_overlay) return Promise.resolve(false);

        return new Promise(function (resolve) {
            var settled = false;
            _lastFocused = document.activeElement;

            var overlay = _el('div', 'amc-overlay');
            overlay.setAttribute('role', 'presentation');

            var modal = _el('div', 'amc-modal');
            modal.setAttribute('role', 'dialog');
            modal.setAttribute('aria-modal', 'true');
            modal.setAttribute('aria-labelledby', 'amc-title');
            modal.setAttribute('aria-describedby', 'amc-body');
            modal.setAttribute('data-auto-mode-dialog', '1');

            var eyebrow = _el('div', 'amc-eyebrow');
            eyebrow.setAttribute('aria-hidden', 'true');
            var eyIcon = _el('i', 'fa-solid fa-bolt');
            eyebrow.appendChild(eyIcon);
            eyebrow.appendChild(_el('span', '', EYEBROW));

            var title = _el('h2', 'amc-title', DIALOG_TITLE);
            title.id = 'amc-title';

            var body = _el('div', 'amc-body');
            body.id = 'amc-body';
            body.appendChild(_el('p', 'amc-intro', INTRO));

            var list = _el('ul', 'amc-points');
            POINTS.forEach(function (pt) {
                var li = _el('li', 'amc-point');
                var dot = _el('i', 'fa-solid fa-circle-check amc-point-icon');
                dot.setAttribute('aria-hidden', 'true');
                li.appendChild(dot);
                li.appendChild(_el('span', 'amc-point-text', pt));
                list.appendChild(li);
            });
            body.appendChild(list);

            var actions = _el('div', 'amc-actions');
            var cancelBtn = _el('button', 'amc-btn amc-btn-cancel', CANCEL_LABEL);
            cancelBtn.type = 'button';
            cancelBtn.setAttribute('data-auto-mode-cancel', '1');
            var confirmBtn = _el('button', 'amc-btn amc-btn-confirm', CONFIRM_LABEL);
            confirmBtn.type = 'button';
            confirmBtn.setAttribute('data-auto-mode-confirm', '1');
            actions.appendChild(cancelBtn);
            actions.appendChild(confirmBtn);

            modal.appendChild(eyebrow);
            modal.appendChild(title);
            modal.appendChild(body);
            modal.appendChild(actions);
            overlay.appendChild(modal);

            _mountRoot().appendChild(overlay);
            _overlay = overlay;

            function _finish(accepted) {
                if (settled) return;
                settled = true;
                _teardown();
                if (accepted) onConfirm();
                else onCancel();
                resolve(accepted);
            }

            cancelBtn.addEventListener('click', function () { _finish(false); });
            confirmBtn.addEventListener('click', function () { _finish(true); });
            overlay.addEventListener('mousedown', function (e) {
                if (e.target === overlay) _finish(false);
            });

            _onKeydown = function (e) {
                if (e.key === 'Escape') {
                    e.preventDefault();
                    _finish(false);
                    return;
                }
                if (e.key !== 'Tab') return;
                var focusables = [cancelBtn, confirmBtn];
                var active = document.activeElement;
                if (e.shiftKey && active === focusables[0]) {
                    e.preventDefault();
                    focusables[1].focus();
                } else if (!e.shiftKey && active === focusables[1]) {
                    e.preventDefault();
                    focusables[0].focus();
                } else if (!modal.contains(active)) {
                    e.preventDefault();
                    focusables[0].focus();
                }
            };
            document.addEventListener('keydown', _onKeydown, true);
            confirmBtn.focus();
        });
    }

    /**
     * Build the "Auto mode" section for the legacy SecurityTab (B6).
     */
    function renderSecuritySection() {
        var wrap = _el('div', 'mt-8 border-t border-slate-700 pt-6');
        wrap.setAttribute('data-security-auto-mode', '1');
        var h = _el('h3', 'text-lg font-bold text-white mb-2 flex items-center');
        var icon = _el('i', 'fa-solid fa-bolt mr-2 text-amber-400');
        icon.setAttribute('aria-hidden', 'true');
        h.appendChild(icon);
        h.appendChild(_el('span', '', TITLE));
        wrap.appendChild(h);
        wrap.appendChild(_el('p', 'text-xs text-gray-500 mb-3', INTRO));

        var card = _el('div', 'rounded-lg border border-slate-700 bg-black/20 p-3 space-y-2');
        POINTS.forEach(function (pt) {
            var row = _el('div', 'flex items-start gap-2 text-xs text-gray-300');
            var ic = _el('i', 'fa-solid fa-circle-check mt-0.5 text-amber-400');
            ic.setAttribute('aria-hidden', 'true');
            row.appendChild(ic);
            row.appendChild(_el('span', '', pt));
            card.appendChild(row);
        });
        wrap.appendChild(card);
        return wrap;
    }

    function _attachAutoGroup(bypassContainer) {
        if (!bypassContainer || typeof bypassContainer.closest !== 'function') return null;
        var bypassGroup = bypassContainer.closest('[data-settings-group="bypass-walls"]');
        if (!bypassGroup || !bypassGroup.parentNode) return null;
        var host = bypassGroup.parentNode;
        var existing = host.querySelector('[data-security-auto-mode="1"]');
        if (existing) return existing;

        var group = _el('section', 'hr-settings-group');
        group.setAttribute('data-settings-group', 'auto-mode');
        group.setAttribute('data-security-auto-mode', '1');

        group.appendChild(_el('h3', 'hr-settings-group-title', TITLE));
        group.appendChild(_el('p', 'hr-settings-group-blurb', INTRO));

        var card = _el('div', 'hr-settings-card');
        POINTS.forEach(function (pt, idx) {
            var row = _el('div', 'hr-setting-row amc-settings-row');
            if (idx > 0) row.style.borderTop = 'var(--set-hair)';
            var copy = _el('div', 'hr-setting-copy');
            var line = _el('div', 'hr-setting-label-line');
            var ic = _el('i', 'fa-solid fa-circle-check amc-settings-icon');
            ic.setAttribute('aria-hidden', 'true');
            line.appendChild(ic);
            line.appendChild(_el('div', 'hr-setting-label amc-settings-point', pt));
            copy.appendChild(line);
            row.appendChild(copy);
            card.appendChild(row);
        });
        group.appendChild(card);

        host.insertBefore(group, bypassGroup.nextSibling);
        return group;
    }

    /**
     * Mount the "Auto mode" group inside live Settings -> Behaviour & permissions
     * (desktop + phone), right beside "What still stops in bypass mode" (B6).
     * Idempotent: never duplicates when Settings reopens; retries once after
     * DOM attachment when the settings shelf renders into a detached container.
     */
    function mountInBehaviourSettings(bypassContainer) {
        var attached = _attachAutoGroup(bypassContainer);
        if (attached) return attached;
        if (bypassContainer && typeof setTimeout === 'function') {
            setTimeout(function () { _attachAutoGroup(bypassContainer); }, 0);
        }
        return null;
    }

    window.HRAutoModeCopy = {
        STORAGE_KEY: STORAGE_KEY,
        TITLE: TITLE,
        DIALOG_TITLE: DIALOG_TITLE,
        EYEBROW: EYEBROW,
        INTRO: INTRO,
        POINTS: POINTS,
        RETRY_SENTENCE: RETRY_SENTENCE,
        PAUSE_HEADING: PAUSE_HEADING,
        PAUSE_SUBTITLE: PAUSE_SUBTITLE,
        CATEGORY_LABELS: CATEGORY_LABELS,
        categoryLabel: categoryLabel,
        CANCEL_LABEL: CANCEL_LABEL,
        CONFIRM_LABEL: CONFIRM_LABEL,
        openAutoDialog: openAutoDialog,
        renderSecuritySection: renderSecuritySection,
        mountInBehaviourSettings: mountInBehaviourSettings
    };
})();
