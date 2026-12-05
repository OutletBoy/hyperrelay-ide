'use strict';

/*
 * The chat-size meter (composer, status bar, phone chat head).
 *
 * chatsize-c C2: the meter shows the chat's TRUE size -- the last provider
 * call's whole prompt against the model's window, "166.7K of 1M, 17%" --
 * from the `fill` reading on each context_stats frame (built by
 * server/engine_rebuild/context_fill.py). It never adds calls up and never
 * shows 0 for a size nobody read. A reading older than FRESH_SEC says how
 * long ago it was read instead of a number; hover, tap or Enter tells its
 * age and that the IDE does not refresh a chat by itself yet.
 *
 * Plan: docs/PLANS/loop-mods/2026-11-20-chatsize-the-seat-sees-its-true-size-and-steers-its-refresh-point.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/token-budget-bar.md
 * Tests: tests/test_context_fill_ui.js (run from tests/test_context_fill.py)
 */

// The server's own freshness (context_fill.FRESH_SEC): one rule, two sides.
export const FRESH_SEC = 15 * 60;
const TICK_MS = 30 * 1000;
const NO_REFRESH = 'The IDE does not refresh a chat by itself yet.';

let _bars = [];
let _last = { fill: null, receivedAt: 0 };
let _timer = null;

export function initTokenBudgetBar(root) {
    const scope = root || document;
    _bars = Array.from(scope.querySelectorAll('.token-budget'));
    if (_bars.length === 0) {
        console.warn('[token-budget-bar] No .token-budget elements found in DOM');
        return;
    }
    for (const el of _bars) {
        el.tabIndex = 0;
        el.addEventListener('click', _tellTip);
        el.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); _tellTip(); }
        });
    }
    _draw(Date.now());
    if (_timer === null && typeof setInterval === 'function') {
        // Redraw so a reading turns into its age while the chat sits idle.
        _timer = setInterval(() => _draw(Date.now()), TICK_MS);
        if (_timer && typeof _timer.unref === 'function') _timer.unref();
    }
}

export function updateTokenBudget(stats, now) {
    // The last frame wins, a torn one included: the server already carries
    // the chat's last good reading forward, so a frame without one means
    // nothing is known for this chat.
    _last = { fill: readFill(stats), receivedAt: typeof now === 'number' ? now : Date.now() };
    _draw(_last.receivedAt);
}

/* The frame's reading, or null for a missing or torn one. */
export function readFill(stats) {
    const f = stats && stats.fill;
    if (!f || typeof f !== 'object') return null;
    const whole = (n) => Number.isInteger(n) && n >= 0;
    if (!whole(f.tokens) || !whole(f.window) || f.window === 0 || !whole(f.age_sec)) return null;
    return { tokens: f.tokens, window: f.window, window_known: f.window_known === true,
             age_sec: f.age_sec };
}

/* 166700 -> "166.7K", 1000000 -> "1M" (integer rounding, as the server's
 * context_fill._tokens and the loop's own_tools._tokens). */
export function tokensWords(n) {
    let tenths = Math.floor((n + 50) / 100);
    let unit = 'K';
    if (tenths >= 10000) { tenths = Math.floor((n + 50000) / 100000); unit = 'M'; }
    const whole = Math.floor(tenths / 10);
    const part = tenths % 10;
    return String(whole) + (part ? '.' + part : '') + unit;
}

function _ageWords(sec) {
    const mins = Math.floor(sec / 60);
    return mins < 120 ? mins + ' min' : Math.floor(mins / 60) + ' h';
}

/* What the meter draws for a reading `ageSec` old (null: none). `words` is
 * the server's context_fill.fill_words, byte for byte. */
export function describeFill(fill, ageSec) {
    if (!fill) {
        return { state: 'none', width: 0, count: 'not read yet', of: '',
                 words: 'size not read yet',
                 tip: 'Chat size not read yet: it is read after each reply. ' + NO_REFRESH };
    }
    if (ageSec > FRESH_SEC) {
        const words = 'size not read for ' + _ageWords(ageSec);
        return { state: 'stale', width: 0, count: 'not read for ' + _ageWords(ageSec), of: '',
                 words, tip: 'Chat ' + words + '. ' + NO_REFRESH };
    }
    const pct = (fill.tokens * 100) / fill.window;
    const shown = Math.floor(pct + 0.5);
    const win = tokensWords(fill.window);
    const words = tokensWords(fill.tokens) + ' of ' + win
        + (fill.window_known ? '' : ' (window not known)') + ', ' + shown + '%';
    const read = ageSec < 60 ? 'read just now' : 'read ' + _ageWords(ageSec) + ' ago';
    return {
        state: pct > 95 ? 'danger' : pct > 85 ? 'warn' : 'normal',
        width: Math.min(pct, 100),
        count: tokensWords(fill.tokens),
        of: ' of ' + (fill.window_known ? '' : '~') + win + ', ' + shown + '%',
        words,
        tip: 'Chat size ' + words + ', ' + read + '. ' + NO_REFRESH,
    };
}

function _view(now) {
    const fill = _last.fill;
    const age = fill ? fill.age_sec + Math.max(0, Math.floor((now - _last.receivedAt) / 1000)) : 0;
    return describeFill(fill, age);
}

function _draw(now) {
    if (_bars.length === 0) return;
    const view = _view(now);
    for (const el of _bars) {
        el.setAttribute('data-state', view.state);
        el.setAttribute('aria-label', 'Chat size: ' + view.words);
        el.setAttribute('title', view.tip);

        const fillEl = el.querySelector('.tb-fill');
        if (fillEl) fillEl.style.width = view.width.toFixed(1) + '%';

        const count = el.querySelector('.tb-count');
        if (count) {
            const doc = count.ownerDocument || document;
            const of = doc.createElement('span');
            of.className = 'of';
            of.textContent = view.of;
            count.replaceChildren(doc.createTextNode(view.count), of);
        }
    }
}

function _tellTip() {
    const tip = _view(Date.now()).tip;
    if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
        window.showToast(tip, 'info');
    }
}
