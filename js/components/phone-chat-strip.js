/*
 * phone-chat-strip.js -- one-tap chat switcher for the phone shell.
 *
 * Plan: docs/PLANS/ide-phone/
 *       2026-09-18-pf4-phonelayout-chats-switch-in-one-tap.md
 *
 * A horizontal strip above the composer. Each chip is one tap from the
 * chat screen. Reads window.availableChats / window.currentChat from
 * chat-list.js and calls window.switchChat / window.createNewChat.
 * No second chat list.
 */
(function () {
    'use strict';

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

    function chats() {
        return Array.isArray(window.availableChats) ? window.availableChats.slice() : [];
    }

    function labelOf(filename) {
        return String(filename || '').replace(/\.json$/i, '') || filename;
    }

    function host() {
        return document.getElementById('hr-chat-strip');
    }

    function listHost() {
        return document.getElementById('hr-chat-strip-list');
    }

    function nextChatName() {
        var used = {};
        chats().forEach(function (file) {
            used[labelOf(file).toLowerCase()] = true;
        });
        var n = 1;
        var name;
        do {
            name = 'Chat ' + n;
            n += 1;
        } while (used[name.toLowerCase()]);
        return name;
    }

    function onNew() {
        if (typeof window.createNewChat !== 'function') { return; }
        window.createNewChat(nextChatName());
    }

    function mount() {
        if (host()) {
            sync();
            return;
        }
        var composer = document.querySelector('.composer');
        if (!composer || !composer.parentNode) { return; }
        var newBtn = el('button', {
            id: 'hr-chat-strip-new',
            type: 'button',
            class: 'hr-chat-chip hr-chat-chip-new',
            'aria-label': 'New chat'
        }, [el('i', { class: 'ri-add-line', 'aria-hidden': 'true' })]);
        newBtn.addEventListener('click', onNew);
        var strip = el('div', {
            id: 'hr-chat-strip',
            role: 'navigation',
            'aria-label': 'Chats'
        }, [
            newBtn,
            el('div', { id: 'hr-chat-strip-list', role: 'list' })
        ]);
        composer.parentNode.insertBefore(strip, composer);
        sync();
    }

    function current() {
        return String(window.currentChat || '').trim();
    }

    function sync() {
        var list = listHost();
        if (!list) { return; }
        list.textContent = '';
        var currentFile = current();
        chats().forEach(function (file) {
            var selected = file === currentFile;
            var chip = el('button', {
                type: 'button',
                class: selected ? 'hr-chat-chip hr-chat-chip-current' : 'hr-chat-chip',
                role: 'listitem',
                'data-chat-file': file,
                'aria-current': selected ? 'true' : 'false',
                text: labelOf(file)
            });
            chip.addEventListener('click', function () {
                if (typeof window.switchChat === 'function') {
                    window.switchChat(file);
                }
            });
            list.appendChild(chip);
        });
    }

    document.addEventListener('hyperrelay:chat-changed', function () { sync(); });

    window.PhoneChatStrip = {
        mount: mount,
        sync: sync
    };
})();
