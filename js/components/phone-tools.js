/*
 * phone-tools.js -- the "More" tray: every chat-box control the PC shows,
 * one tap away on the phone.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-23-phoneparity-the-phone-is-the-desktop.md
 *       (phoneparity-ui; census rows 1-4 and 11:
 *       docs/superpowers/handbacks/2026-09-24-phoneparity-ui/census.md)
 *
 * WHAT THIS IS. On the PC the chat box has three rows: controls (Mode, the
 * relay target, the chat's model, decision history, the
 * grants chip), chips (Tree, File, Relay, Artifacts, Compaction, /compact)
 * and a hint line. The phone showed the Mode button and nothing else, so
 * everything else could not be reached at all. A "More" button now sits
 * beside Mode. Tapped, it opens the SAME rows in place, above the text box --
 * the same elements with the same handlers, never copies -- sized for a
 * thumb. Tapped again (or Escape), they fold away and the chat gets its
 * space back.
 *
 * The PC keeps its phone-mode switch in the top toolbar, which a phone has no
 * room for; so the open tray also carries a "Phone mode" button that opens
 * the same panel, and says whether phone mode is on (the chip that says so at
 * the PC is PC-only -- phone-mode-toggle.js).
 *
 * The state is one attribute on <body>, data-phone-tools="open"; the
 * stylesheet (phone-tools.css) does the rest.
 */
(function () {
    'use strict';

    var mounted = false;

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

    function isOpen() {
        return document.body.getAttribute('data-phone-tools') === 'open';
    }

    function setOpen(open) {
        if (open) { document.body.setAttribute('data-phone-tools', 'open'); }
        else { document.body.removeAttribute('data-phone-tools'); }
        var button = document.getElementById('hr-phone-tools-btn');
        if (button) { button.setAttribute('aria-expanded', open ? 'true' : 'false'); }
        if (open) { syncPhoneMode(); }
    }

    function phoneModeLabel() {
        var pm = window.PhoneMode;
        var state = pm && typeof pm.get === 'function' ? pm.get() : null;
        if (!state) { return 'Phone mode'; }
        return state.on ? 'Phone mode: on' : 'Phone mode: off';
    }

    function syncPhoneMode() {
        var label = document.getElementById('hr-phone-mode-open-label');
        if (label) { label.textContent = phoneModeLabel(); }
    }

    function buildButton() {
        var button = el('button', {
            id: 'hr-phone-tools-btn',
            type: 'button',
            class: 'hr-phone-tools-btn',
            'aria-expanded': 'false',
            'aria-label': 'More chat controls'
        }, [
            el('i', { class: 'ri-more-fill', 'aria-hidden': 'true' }),
            el('span', { class: 'hr-phone-tools-label', text: 'More' })
        ]);
        button.addEventListener('click', function () { setOpen(!isOpen()); });
        return button;
    }

    function buildIdeRow() {
        var open = el('button', {
            id: 'hr-phone-mode-open',
            type: 'button',
            class: 'hr-phone-mode-open',
            'aria-haspopup': 'dialog',
            'aria-expanded': 'false'
        }, [
            el('i', { class: 'ri-smartphone-line', 'aria-hidden': 'true' }),
            el('span', { id: 'hr-phone-mode-open-label', text: phoneModeLabel() })
        ]);
        open.addEventListener('click', function () {
            if (window.PhoneModePanel) { window.PhoneModePanel.toggle(open); }
        });
        return el('div', {
            id: 'hr-phone-tools-ide',
            role: 'group',
            'aria-label': 'IDE'
        }, [open]);
    }

    function mount() {
        if (mounted) { return; }
        var controls = document.querySelector('.composer .composer-controls');
        var mode = document.getElementById('mode-select');
        var input = document.querySelector('.composer .composer-input');
        if (!controls || !mode || !input) { return; }
        mounted = true;
        controls.insertBefore(buildButton(), mode.nextSibling);
        input.parentNode.insertBefore(buildIdeRow(), input);

        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && isOpen()) {
                setOpen(false);
                var button = document.getElementById('hr-phone-tools-btn');
                if (button) { button.focus(); }
            }
        });
        if (window.PhoneMode && typeof window.PhoneMode.onChange === 'function') {
            window.PhoneMode.onChange(syncPhoneMode);
        }
        /* Back on the PC layout the tray has no meaning: nothing of it stays. */
        if (window.PhoneShell && typeof window.PhoneShell.onChange === 'function') {
            window.PhoneShell.onChange(function (info) {
                if (info && info.shell !== 'phone' && isOpen()) { setOpen(false); }
            });
        }
    }

    window.PhoneTools = {
        mount: mount,
        isOpen: isOpen,
        open: function () { setOpen(true); },
        close: function () { setOpen(false); }
    };
})();
