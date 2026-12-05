/**
 * bypass-danger-badge.js -- persistent click-to-exit danger badge for BYPASS mode
 * (C2 Slice F3).
 *
 * While the session's interaction mode is `bypass` (true yolo -- tools auto-run with
 * no per-action approval), a persistent RED danger badge sits on the mode selector
 * (spec sec.6: "persistent NON-INTRUSIVE danger indicator"). The badge is ITSELF the
 * exit control: one click (or Enter/Space) drops straight to CODE -- the deterministic
 * safe default that asks before every action (design fork, LA-locked 2026-07-03:
 * exit -> CODE, NOT the prior mode). Escalation into bypass is gated (the typed-consent
 * modal); DE-escalation out of it is instant + one-click.
 *
 * The badge rides the mode-change repaint: it subscribes to the
 * `hyperrelay:interaction-mode-committed` event (fired by commitInteractionMode --
 * the single funnel) and mounts iff the committed mode is bypass, unmounts otherwise.
 * On load it mounts if the restored mode is already bypass. Clicking it calls
 * commitInteractionMode('code'), which fires the same event with mode='code' -> the
 * badge unmounts + the selector repaints (border drops from red back to cyan).
 *
 * STATELESS: mount/unmount is derived purely from the live mode; nothing is persisted
 * here (the mode itself is persisted by the commitInteractionMode funnel, as for every
 * mode). Copy lives in js/components/bypass-consent-copy.js (Task 4); this component
 * owns behavior, never wording. Scoped styles: styles/bypass-danger-badge.css.
 */

import {
    BYPASS_BADGE_LABEL,
    BYPASS_BADGE_ARIA_LABEL,
    BYPASS_BADGE_TOOLTIP,
} from './bypass-consent-copy.js';

function _esc(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

const _BADGE_ID = 'bypass-danger-badge';

function _host() {
    // Prefer the dedicated root next to the mode selector; fall back to the mode-select
    // parent, then document.body -- the badge is always reachable regardless of layout.
    return document.getElementById('bypass-badge-root')
        || (document.getElementById('mode-select') && document.getElementById('mode-select').parentNode)
        || document.body;
}

function _exitToCode() {
    // One-click de-escalation to the safe default. commitInteractionMode is the single
    // funnel; committing 'code' fires the mode-committed event -> _sync unmounts this badge.
    if (typeof window.commitInteractionMode === 'function') {
        window.commitInteractionMode('code');
    }
}

function mount() {
    if (document.getElementById(_BADGE_ID)) return;   // already mounted -- idempotent
    const host = _host();
    if (!host) return;
    const badge = document.createElement('span');
    badge.id = _BADGE_ID;
    badge.className = 'bdb-badge';
    badge.setAttribute('role', 'button');
    badge.setAttribute('tabindex', '0');
    badge.setAttribute('aria-label', _esc(BYPASS_BADGE_ARIA_LABEL));
    badge.setAttribute('title', _esc(BYPASS_BADGE_TOOLTIP));
    badge.innerHTML =
        '<i class="fa-solid fa-triangle-exclamation bdb-icon" aria-hidden="true"></i>' +
        '<span class="bdb-label">' + _esc(BYPASS_BADGE_LABEL) + '</span>' +
        '<i class="fa-solid fa-xmark bdb-exit" aria-hidden="true"></i>';
    badge.addEventListener('click', _exitToCode);
    badge.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') {
            e.preventDefault();
            _exitToCode();
        }
    });
    host.appendChild(badge);
}

function unmount() {
    const el = document.getElementById(_BADGE_ID);
    if (el && el.parentNode) el.parentNode.removeChild(el);
}

function _sync(mode) {
    if (mode === 'bypass') mount();
    else unmount();
}

// Ride the mode-change repaint: mount/unmount follows the committed mode.
document.addEventListener('hyperrelay:interaction-mode-committed', function (e) {
    _sync(e && e.detail ? e.detail.mode : window.interactionMode);
});

// Mount on load if the restored session mode is already bypass.
if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { _sync(window.interactionMode); });
    } else {
        _sync(window.interactionMode);
    }
}

window.BypassDangerBadge = { mount, unmount };

export { mount, unmount };
