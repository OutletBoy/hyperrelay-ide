/*
 * phonemode -- the toolbar switch, the chip that cannot be hidden while phone
 * mode is on, and the page the phone gets when the switch is turned off
 * underneath it.
 *
 * THE SAME SWITCH ON THE PHONE AS AT THE PC (phoneparity, 2026-09-23).
 *
 *   Everywhere, this mounts the switch and owns the state every other
 *   phone-mode component reads; the /api/phonemode surface answers the phone
 *   as it answers the PC (the LA: "it should act just like the desktop mode").
 *   The chip -- a warning for the person AT THE PC that the IDE is reachable
 *   from elsewhere -- is mounted at the PC only; on the phone it covered the
 *   chat box and said nothing new. Off is in the panel and in Settings there.
 *
 *   Two things are added on the phone, and neither takes anything away:
 *   the watchdog -- the moment the IDE stops being reachable, the phone gets
 *   a plain page that says so, instead of the browser's own "this site can't
 *   be reached" -- and one question before Off, because Off closes the door
 *   the phone is standing in (offNeedsAsk). The question is asked INLINE by
 *   the control that was pressed -- the Phone mode panel and Settings step 3
 *   -- in the IDE's own style, as Make a new key is, focus on Cancel; never
 *   the browser's own confirm() (SUPERVISOR ruling 2026-09-23).
 *
 * The off page is the one thing here that cannot be fetched when it is needed,
 * because by then the server is gone. Its three strings are therefore carried
 * in this file AND ruled in server/phonemode.py, and tests/test_phonemode.py
 * pins this copy to that one verbatim.
 *
 * State machine (universal-frontend-design-master section 8):
 *   unknown -> off -> working -> on -> working -> off
 *   plus `locked`, a start from the launcher: on, and not ours to turn off.
 * Every visible surface renders from that state and from nothing else.
 */
(function () {
    'use strict';

    var API = '/api/phonemode';
    var PROBE = '/api/health';

    /* The phone polls this often, and gives up after this many refusals in a
     * row. Three at two seconds is about six seconds of a wifi blip absorbed
     * before the page changes -- long enough not to cry wolf in a lift, short
     * enough that the person is not left staring at a frozen IDE. */
    var WATCH_INTERVAL_MS = 2000;
    var WATCH_FAILURES = 3;

    /* Ruled in server/phonemode.py UI_TEXT; pinned verbatim by
     * tests/test_phonemode.py. Do not edit one copy alone. */
    var OFF_PAGE = {
        title: 'Phone mode was turned off on the PC.',
        body: 'This IDE is not on your wifi any more. Turn phone mode back on at the PC to use it from here again.',
        retry: 'Check again'
    };

    var state = null;
    var listeners = [];
    var busy = false;

    // ------------------------------------------------------------ helpers

    function el(tag, props, kids) {
        var node = document.createElement(tag);
        Object.keys(props || {}).forEach(function (key) {
            if (key === 'text') { node.textContent = props[key]; return; }
            if (key === 'class') { node.className = props[key]; return; }
            node.setAttribute(key, props[key]);
        });
        (kids || []).forEach(function (kid) { node.appendChild(kid); });
        return node;
    }

    function svg(paths, extra) {
        var ns = 'http://www.w3.org/2000/svg';
        var root = document.createElementNS(ns, 'svg');
        root.setAttribute('viewBox', '0 0 24 24');
        root.setAttribute('fill', 'none');
        root.setAttribute('stroke', 'currentColor');
        root.setAttribute('stroke-width', extra || '1.6');
        root.setAttribute('stroke-linecap', 'round');
        root.setAttribute('stroke-linejoin', 'round');
        root.setAttribute('aria-hidden', 'true');
        paths.forEach(function (d) {
            var path = document.createElementNS(ns, 'path');
            path.setAttribute('d', d);
            root.appendChild(path);
        });
        return root;
    }

    function phoneGlyph() {
        return svg(['M7 2.5h10a1.5 1.5 0 0 1 1.5 1.5v16a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 20V4A1.5 1.5 0 0 1 7 2.5z',
                    'M10.5 18.5h3']);
    }

    function cautionGlyph() {
        return svg(['M12 3.8 2.6 20.2h18.8L12 3.8z', 'M12 10v4.2', 'M12 17.2v.1']);
    }

    /* Where is this page being read? Loopback means the person is at the PC.
     * Everything else -- the wifi address, a Tailscale name, another machine
     * entirely -- is "not at the PC". It decides only the watchdog and the
     * question before Off; it hides nothing. */
    function atThePc() {
        var host = (window.location.hostname || '').toLowerCase();
        return host === '127.0.0.1' || host === 'localhost' || host === '::1' ||
               host === '[::1]' || host === '';
    }

    function announce(message) {
        var live = document.getElementById('phone-mode-live');
        if (live) { live.textContent = message; }
    }

    function publish() {
        listeners.slice().forEach(function (fn) {
            try { fn(state); } catch (err) { console.warn('[phone mode] listener failed', err); }
        });
    }

    // --------------------------------------------------------- the server

    function readState() {
        return fetch(API, { cache: 'no-store' }).then(function (res) {
            if (!res.ok) { return null; }
            return res.json();
        }).catch(function () { return null; });
    }

    /* Off from the phone closes the door this page came in through, so the
     * control that was pressed asks first, inline. At the PC nothing is taken
     * away, and nothing is asked. */
    function offNeedsAsk() {
        return !atThePc();
    }

    /* The ask's words: the server's ruled ones (UI_TEXT
     * turn_off_from_phone_*), with the same sentences for a state that has not
     * arrived yet. */
    function offAskWords() {
        var text = (state && state.text) || {};
        return {
            ask: text.turn_off_from_phone_ask ||
                'Turn phone mode off? This phone will lose the IDE until phone mode is turned back on at the PC.',
            yes: text.turn_off_from_phone_confirm_label || 'Yes, turn it off',
            cancel: text.turn_off_from_phone_cancel_label || 'Cancel'
        };
    }

    /* Off. From the phone it goes only with the person's Yes to the inline
     * ask ({ confirmed: true }); without one nothing is sent and the answer
     * says `declined`, so a caller never reports it as "did not turn off". */
    function turnOff(opts) {
        if (offNeedsAsk() && !(opts && opts.confirmed === true)) {
            return Promise.resolve(Object.assign({}, state || {}, { declined: true }));
        }
        return flip('/off');
    }

    function flip(path) {
        if (busy) { return Promise.resolve(state); }
        busy = true;
        render();
        return fetch(API + path, { method: 'POST', cache: 'no-store' })
            .then(function (res) { return res.json(); })
            .catch(function () {
                return { ok: false, problem: '', on: state ? state.on : false };
            })
            .then(function (next) {
                busy = false;
                if (next && typeof next.on === 'boolean') { state = next; }
                render();
                publish();
                announce(state && state.on
                    ? (state.text && state.text.panel_title) || ''
                    : (state.text && state.text.panel_title_off) || '');
                return state;
            });
    }

    // ------------------------------------------- the switch and the chip

    var toggleBtn = null;
    var chip = null;
    var chipText = null;
    var toggleLabel = null;

    function buildToggle() {
        /* The literal is what the switch says for the few milliseconds before
         * the first state arrives; render() replaces it with the ruled word,
         * so the toolbar has the same one home for its wording as the panel. */
        toggleLabel = el('span', { text: 'Phone mode' });
        var label = toggleLabel;
        var button = el('button', {
            id: 'phone-mode-toggle',
            type: 'button',
            'aria-pressed': 'false',
            'aria-haspopup': 'dialog',
            'aria-expanded': 'false'
        }, [phoneGlyph(), label]);
        button.addEventListener('click', function () {
            if (window.PhoneModePanel) { window.PhoneModePanel.toggle(button); }
        });
        return button;
    }

    function buildChip() {
        chipText = el('span', { class: 'pm-chip-text' });
        var off = el('button', {
            id: 'phone-mode-chip-off',
            type: 'button',
            'aria-label': 'Turn phone mode off'
        });
        off.textContent = 'Off';
        off.addEventListener('click', function () { turnOff(); });
        var glyph = cautionGlyph();
        glyph.setAttribute('class', 'pm-chip-glyph');
        return el('div', {
            id: 'phone-mode-chip',
            role: 'status',
            hidden: 'hidden'
        }, [glyph, chipText, off]);
    }

    /* ide-toolbar.js writes its own markup into #ide-toolbar on
     * DOMContentLoaded, so anything put there before it runs is erased. This
     * appends after it AND watches for it happening again -- a switch that
     * vanishes because another component re-rendered around it is the same
     * failure as never mounting it. */
    function mountToggle() {
        var bar = document.getElementById('ide-toolbar');
        if (!bar) { return; }
        if (!toggleBtn) { toggleBtn = buildToggle(); }
        if (toggleBtn.parentNode !== bar) { bar.insertBefore(toggleBtn, bar.firstChild); }
    }

    function watchToolbar() {
        var bar = document.getElementById('ide-toolbar');
        if (!bar || typeof MutationObserver === 'undefined') { return; }
        new MutationObserver(function () { mountToggle(); }).observe(bar, { childList: true });
    }

    function render() {
        var on = !!(state && state.on);
        var locked = !!(state && state.locked_by_launcher);
        var text = (state && state.text) || {};
        if (toggleBtn) {
            if (toggleLabel && text.toolbar_label) { toggleLabel.textContent = text.toolbar_label; }
            toggleBtn.setAttribute('aria-pressed', String(on));
            var hint = busy ? (text.busy_label || 'Working...')
                            : (on ? text.panel_title : text.toolbar_hint) || '';
            toggleBtn.title = hint;
            toggleBtn.setAttribute('aria-label', (text.toolbar_label || 'Phone mode') + '. ' + hint);
        }
        if (chip) {
            /* The address says "this PC"; the server has the last word. A
             * phone reaching it through a tunnel on localhost reads as the PC
             * by address, and at_this_pc false hides the chip there too. */
            chip.hidden = !on || !!(state && state.at_this_pc === false);
            /* Which sentence, decided the same way the panel decides its
             * layout: READY plus a url that exists, never `installed`. The
             * chip must not say "your devices, anywhere" while the anywhere
             * door is a code that cannot work. */
            var tailscale = (state && state.tailscale) || {};
            var anywhere = !!(tailscale.ready && state && state.anywhere_url);
            if (on && chipText) {
                chipText.textContent =
                    (anywhere ? text.chip_text_anywhere : text.chip_text) || '';
            }
            var offBtn = document.getElementById('phone-mode-chip-off');
            if (offBtn) {
                offBtn.disabled = busy || locked;
                var offLabel = busy ? (text.busy_label || 'Working...')
                                    : (text.chip_off_label || 'Off');
                offBtn.textContent = offLabel;
                /* A DEAD CONTROL SAYS WHY. The chip is the control the person
                 * actually reaches for -- the panel has to be opened first --
                 * so when the launcher holds the door, the sentence explaining
                 * it belongs HERE too, not only inside a panel they have not
                 * opened. It is read off the payload (`locked_note`, the very
                 * field the panel renders), so there is ONE copy of the
                 * sentence and one place to change it.
                 *
                 * Cleared on the way out, both polarities: a reason left behind
                 * would explain a control that is working perfectly well. */
                var why = (locked && state && state.locked_note) || '';
                offBtn.title = why;
                if (why) {
                    offBtn.setAttribute('aria-label', offLabel + '. ' + why);
                } else {
                    offBtn.removeAttribute('aria-label');
                }
            }
        }
    }

    // ------------------------------------- the watchdog (not at the PC)

    var offPage = null;
    var failures = 0;
    var timer = null;

    function showOffPage() {
        if (offPage) { return; }
        var retry = el('button', { id: 'phone-mode-off-retry', type: 'button' });
        retry.textContent = OFF_PAGE.retry;
        retry.addEventListener('click', function () {
            probe().then(function (alive) { if (alive) { hideOffPage(); } });
        });
        offPage = el('div', {
            id: 'phone-mode-off-page',
            role: 'alertdialog',
            'aria-labelledby': 'phone-mode-off-title'
        }, [
            el('div', { class: 'pm-off-inner' }, [
                el('h1', { id: 'phone-mode-off-title', class: 'pm-off-title', text: OFF_PAGE.title }),
                el('p', { class: 'pm-off-body', text: OFF_PAGE.body }),
                retry
            ])
        ]);
        document.body.appendChild(offPage);
    }

    function hideOffPage() {
        if (offPage && offPage.parentNode) { offPage.parentNode.removeChild(offPage); }
        offPage = null;
        failures = 0;
        if (!timer) { timer = setInterval(tick, WATCH_INTERVAL_MS); }
    }

    /* Two different answers, and they are not the same event.
     *
     * A 403 is the SERVER speaking: it is up, and it no longer knows this
     * phone -- the switch was turned off and on again, minting a new key, so
     * this phone is out and needs a fresh scan. That is definite, and waiting
     * on it would only keep a dead IDE on screen.
     *
     * A rejected fetch is nothing speaking at all, which is equally consistent
     * with a lift, a dead wifi router, or a phone that just woke up. That one
     * is counted, not acted on. */
    function probe() {
        return fetch(PROBE + '?pm=' + Date.now(), { cache: 'no-store' })
            .then(function (res) {
                if (res.status === 403 || res.status === 401) { return 'refused'; }
                return 'alive';
            })
            .catch(function () { return 'silent'; })
            .then(function (answer) {
                if (answer === 'alive') { failures = 0; return true; }
                if (answer === 'refused') { failures = WATCH_FAILURES; return false; }
                failures += 1;
                return false;
            });
    }

    function tick() {
        probe().then(function (alive) {
            if (alive) { return; }
            if (failures >= WATCH_FAILURES) {
                if (timer) { clearInterval(timer); timer = null; }
                showOffPage();
            }
        });
    }

    function armWatchdog() {
        if (timer) { return; }
        timer = setInterval(tick, WATCH_INTERVAL_MS);
        /* A phone that was asleep in a pocket comes back with a stale page;
         * check the moment it is looked at rather than up to two seconds
         * later. A page nobody is looking at stops asking: these probes are
         * also how the PC knows the phone has the IDE open NOW (phonelink D6,
         * server/phonelink.py OPEN_WINDOW_SEC), so a hidden page that kept
         * asking would read as open. The off page, once up, stays stopped
         * until its own Check again. */
        document.addEventListener('visibilitychange', function () {
            if (document.hidden) {
                if (timer) { clearInterval(timer); timer = null; }
                return;
            }
            if (offPage) { return; }
            tick();
            if (!timer) { timer = setInterval(tick, WATCH_INTERVAL_MS); }
        });
    }

    // ------------------------------------------------------------- public

    window.PhoneMode = {
        atThePc: atThePc,
        get: function () { return state; },
        isBusy: function () { return busy; },
        refresh: function () {
            return readState().then(function (next) {
                if (next) { state = next; render(); publish(); }
                return state;
            });
        },
        turnOn: function () { return flip('/on'); },
        turnOff: turnOff,
        offNeedsAsk: offNeedsAsk,
        offAskWords: offAskWords,
        /* Reset key. The door does not move, so the state announcement flip()
         * makes -- "phone mode is on" -- is true but says nothing about what
         * just happened. The ruled completion sentence is spoken over it, AFTER
         * the new state has arrived, so a screen reader hears the consequence
         * ("scan the code again") rather than a restatement of the state. */
        resetKey: function () {
            return flip('/reset').then(function (next) {
                var words = (next && next.text) || {};
                announce(words.reset_key_done || '');
                return next;
            });
        },
        onChange: function (fn) {
            listeners.push(fn);
            return function () {
                listeners = listeners.filter(function (other) { return other !== fn; });
            };
        },
        announce: announce,
        toggleButton: function () { return toggleBtn; }
    };

    document.addEventListener('DOMContentLoaded', function () {
        if (!document.getElementById('phone-mode-live')) {
            document.body.appendChild(el('div', {
                id: 'phone-mode-live',
                class: 'pm-sr-only',
                'aria-live': 'polite',
                'aria-atomic': 'true'
            }));
        }
        if (!atThePc()) {
            armWatchdog();
        }
        mountToggle();
        watchToolbar();
        /* The chip warns the person AT THE PC that the IDE is reachable from
         * elsewhere. On the phone that is true by definition -- the phone is
         * standing in the open door -- so the chip would sit over the chat box
         * on every screen and say nothing new (phoneparity walk, 2026-09-23,
         * screenshot 01). On the phone the same state and Off are reached from
         * the chat box: More > Phone mode opens this panel (phone-tools.js),
         * and Settings > Integrations > Tailscale, step 3, has Off too. */
        if (atThePc()) {
            chip = buildChip();
            document.body.appendChild(chip);
        }
        window.PhoneMode.refresh();
    });
})();
