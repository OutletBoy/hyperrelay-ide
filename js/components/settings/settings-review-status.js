/*
 * Behaviour > Safety review: the one line the old Security panel said that
 * no row says -- whether risky actions are really being checked right now
 * (settingslift S6). The sentence comes from the overseer widget's own
 * A3OverseerSettings.statusLine (a3-overseer-settings.js), so the two never
 * disagree; the state is the one the Safety review rows read and write
 * (settings-stores.js), and the line repaints each time that state changes.
 */
'use strict';

import { overseerState } from './settings-stores.js';

function paint(line) {
    var state = overseerState();
    var Widget = typeof window !== 'undefined' ? window.A3OverseerSettings : null;
    if (!state || !Widget || typeof Widget.statusLine !== 'function') {
        line.hidden = true;
        return;
    }
    var said = Widget.statusLine(state);
    line.hidden = false;
    line.setAttribute('data-tone', said.tone);
    line.textContent = said.text;
}

function renderReviewStatus(host) {
    if (!host || !host.appendChild) return;
    var line = document.createElement('p');
    line.className = 'hr-set-review-status';
    line.setAttribute('data-review-status', '1');
    line.setAttribute('role', 'status');
    host.appendChild(line);
    paint(line);
    var repaint = function () {
        // A closed Settings leaves nothing to repaint; stop listening then.
        if (!line.isConnected) {
            window.removeEventListener('hr-settings-a3-changed', repaint);
            return;
        }
        paint(line);
    };
    window.addEventListener('hr-settings-a3-changed', repaint);
}

export { renderReviewStatus };
