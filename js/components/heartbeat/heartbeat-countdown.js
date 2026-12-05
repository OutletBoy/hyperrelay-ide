/**
 * Heartbeat Countdown Timer
 * Phase 5.1: Shows an accurate countdown to the next heartbeat beat,
 * driven by the backend's GET /api/heartbeat/status API.
 *
 * States:
 *   - Running:  "Next beat in 3m 42s"
 *   - Paused:   "Paused"
 *   - Beat in flight: "Beating..."
 *   - Stopped/hidden: element hidden
 *
 * Polling: Fetches status every 15s to stay in sync (interval changes,
 * pause/resume, stop). The 1s countdown is purely client-side math
 * between polls.
 */
'use strict';

// ── Constants ────────────────────────────────────────────────────
const STATUS_POLL_INTERVAL_MS = 15_000;
const TICK_INTERVAL_MS = 1_000;
const CONTAINER_ID = 'heartbeat-countdown';

// ── State ────────────────────────────────────────────────────────
let _statusPollTimer = null;
let _tickTimer = null;
let _lastStatus = null;        // Latest status payload from backend
let _nextBeatEpochMs = null;   // Computed client-side next-beat timestamp

// ── DOM ──────────────────────────────────────────────────────────

function getContainer() {
    return document.getElementById(CONTAINER_ID);
}

function ensureContainer() {
    let el = getContainer();
    if (el) return el;

    // Insert right after the interaction-mode-selector's parent div
    const modeSelector = document.getElementById('interaction-mode-selector');
    if (!modeSelector) return null;
    const parent = modeSelector.closest('.flex.items-center');
    if (!parent) return null;

    el = document.createElement('div');
    el.id = CONTAINER_ID;
    el.className = 'flex items-center gap-1.5 ml-2 text-[11px] font-mono hidden';
    el.innerHTML =
        '<span class="heartbeat-icon text-rose-400 animate-pulse">&#x1FAB4;</span>' +
        '<span class="heartbeat-label text-gray-400">--</span>';
    parent.parentElement.insertBefore(el, parent.nextSibling);
    return el;
}

function show(text, extraClass) {
    const el = ensureContainer();
    if (!el) return;
    el.classList.remove('hidden');
    const label = el.querySelector('.heartbeat-label');
    if (label) {
        label.textContent = text;
        label.className = 'heartbeat-label ' + (extraClass || 'text-gray-400');
    }
    const icon = el.querySelector('.heartbeat-icon');
    if (icon) {
        icon.className = extraClass === 'text-cyan-400'
            ? 'heartbeat-icon text-cyan-400 animate-pulse'
            : 'heartbeat-icon text-rose-400';
    }
}

function hide() {
    const el = getContainer();
    if (el) el.classList.add('hidden');
}

// ── Countdown Math ───────────────────────────────────────────────

function computeNextBeatMs(status) {
    if (!status || !status.running) return null;

    const intervalMs = (status.interval_seconds || 900) * 1000;
    const lastBeatAt = status.last_beat_at;    // ISO string or null
    const startedAt = status.started_at;        // ISO string or null

    // Use last_beat_at if available, else started_at
    const referenceIso = lastBeatAt || startedAt;
    if (!referenceIso) return null;

    const referenceMs = new Date(referenceIso).getTime();
    if (isNaN(referenceMs)) return null;

    return referenceMs + intervalMs;
}

function formatCountdown(remainingMs) {
    if (remainingMs <= 0) return 'imminent';
    const totalSec = Math.ceil(remainingMs / 1000);
    const h = Math.floor(totalSec / 3600);
    const m = Math.floor((totalSec % 3600) / 60);
    const s = totalSec % 60;
    if (h > 0) return `${h}h ${m}m ${s}s`;
    if (m > 0) return `${m}m ${String(s).padStart(2, '0')}s`;
    return `${s}s`;
}

// ── Tick (every 1s) ──────────────────────────────────────────────

function tick() {
    if (!_lastStatus) { hide(); return; }
    if (!_lastStatus.running) { hide(); return; }

    // Beat in flight
    if (_lastStatus.beat_in_flight) {
        show('Beating...', 'text-cyan-400');
        return;
    }

    // Paused
    if (_lastStatus.paused) {
        show('Paused', 'text-amber-400');
        return;
    }

    // Circuit breaker
    if (_lastStatus.circuit_breaker_paused) {
        show('Circuit Break', 'text-red-400');
        return;
    }

    // Countdown
    if (!_nextBeatEpochMs) {
        show('Waiting...', 'text-gray-500');
        return;
    }

    const remainingMs = _nextBeatEpochMs - Date.now();
    if (remainingMs <= 0) {
        show('imminent', 'text-cyan-400');
    } else {
        show(formatCountdown(remainingMs), 'text-gray-400');
    }
}

// ── Status Polling ───────────────────────────────────────────────

async function fetchAndUpdate() {
    // Only poll when in heartbeat mode
    if (String(window.interactionMode || '').trim() !== 'heartbeat') {
        _lastStatus = null;
        _nextBeatEpochMs = null;
        hide();
        return;
    }

    const agentId = String(window.activeAgentId || '').trim();
    const chatFile = String(window.currentChat || 'default.json').trim() || 'default.json';
    if (!agentId) {
        _lastStatus = null;
        _nextBeatEpochMs = null;
        hide();
        return;
    }

    try {
        const url = `/api/heartbeat/status?agent_id=${encodeURIComponent(agentId)}&chat_file=${encodeURIComponent(chatFile)}`;
        const res = await fetch(url);
        if (!res.ok) return;
        const payload = await res.json();
        // Backend spreads v2_status at top level
        _lastStatus = payload;
        _nextBeatEpochMs = computeNextBeatMs(payload);
    } catch (err) {
        console.warn('[HeartbeatCountdown] Status fetch failed:', err);
    }
}

// ── Lifecycle ────────────────────────────────────────────────────

function start() {
    stop(); // Idempotent
    ensureContainer();
    fetchAndUpdate();
    _statusPollTimer = setInterval(fetchAndUpdate, STATUS_POLL_INTERVAL_MS);
    _tickTimer = setInterval(tick, TICK_INTERVAL_MS);
}

function stop() {
    if (_statusPollTimer) { clearInterval(_statusPollTimer); _statusPollTimer = null; }
    if (_tickTimer) { clearInterval(_tickTimer); _tickTimer = null; }
    _lastStatus = null;
    _nextBeatEpochMs = null;
    hide();
}

// ── Auto-start/stop on mode changes ─────────────────────────────

function onModeChange() {
    const mode = String(window.interactionMode || '').trim();
    if (mode === 'heartbeat') {
        start();
    } else {
        stop();
    }
}

// Listen for mode changes via the selector
document.addEventListener('DOMContentLoaded', () => {
    const selector = document.getElementById('interaction-mode-selector');
    if (selector) {
        selector.addEventListener('change', () => setTimeout(onModeChange, 500));
    }
    // Initial check
    setTimeout(onModeChange, 2000);
});

// Also react to heartbeat indicator updates (start/stop from controller)
document.addEventListener('hyperrelay:heartbeat-indicators-updated', () => {
    setTimeout(onModeChange, 300);
});

// React to programmatic mode commits (e.g. a shared-state delta from another window).
// Setting sel.value programmatically does NOT fire the DOM 'change' event,
// so we listen for the explicit CustomEvent dispatched by commitInteractionMode.
document.addEventListener('hyperrelay:interaction-mode-committed', () => {
    setTimeout(onModeChange, 300);
});

// ── Window Exposure ──────────────────────────────────────────────
window.HeartbeatCountdown = { start, stop, tick, fetchAndUpdate };

export { start, stop, tick, fetchAndUpdate };
