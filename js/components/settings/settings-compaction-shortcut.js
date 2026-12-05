/*
 * The Compaction shortcut beside the chat's context meter (PF-3c decision 3).
 * Desktop: the Settings modal on Compaction. Phone: the Settings sheet, level B
 * Compaction. Every [data-compaction-shortcut] button in the page is bound.
 */
'use strict';

function isPhoneLayout() {
    return typeof document !== 'undefined' && !!document.body
        && document.body.getAttribute('data-shell') === 'phone';
}

function openCompactionSettings() {
    var w = typeof window !== 'undefined' ? window : {};
    if (isPhoneLayout() && w.PhoneShell && typeof w.PhoneShell.openSheet === 'function') {
        w.PhoneShell.openSheet('settings');
        if (w.SettingsPhoneSheet && typeof w.SettingsPhoneSheet.showLevelB === 'function') {
            w.SettingsPhoneSheet.showLevelB('compaction');
        }
        return;
    }
    if (w.settingsModal && typeof w.settingsModal.open === 'function') {
        w.settingsModal.open({ section: 'compaction' });
    }
}

function bindCompactionShortcuts(root) {
    root = root || (typeof document !== 'undefined' ? document : null);
    if (!root || typeof root.querySelectorAll !== 'function') return 0;
    var nodes = root.querySelectorAll('[data-compaction-shortcut]');
    var bound = 0;
    for (var i = 0; i < nodes.length; i++) {
        if (nodes[i].getAttribute('data-compaction-bound') === '1') continue;
        nodes[i].setAttribute('data-compaction-bound', '1');
        nodes[i].addEventListener('click', function (ev) {
            if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
            openCompactionSettings();
        });
        bound += 1;
    }
    return bound;
}

export { isPhoneLayout, openCompactionSettings, bindCompactionShortcuts };
