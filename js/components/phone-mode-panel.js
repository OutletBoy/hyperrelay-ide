/*
 * phonemode -- the panel behind the toolbar switch.
 *
 * It renders from the state phone-mode-toggle.js holds and from nothing else,
 * and every string in it comes from the server's ruled copy (UI_TEXT in
 * server/phonemode.py) rather than from literals here. That is what lets one
 * test read every word this panel can say: the words are data, and the data
 * has one home.
 *
 * WHAT THE PERSON DOES: presses the switch, points a phone camera at the code,
 * and is using the IDE on the phone. Nothing is typed, because the code
 * carries the key. The typed line under it is the fallback for a camera that
 * will not focus, not the main path.
 *
 * OPENING THE PANEL RE-READS THE STATE (decision 3), which re-runs Tailscale
 * detection. That is what makes step 3 of "set up once" -- come back here,
 * this box fills in by itself -- a true sentence.
 *
 * Write-side affordances and their success feedback
 * (universal-ui-spec-completeness sections 3 and 4):
 *
 *   Copy              sync-completion. Past tense, tick colour, 1.2s, reverts.
 *                     aria-live: the ruled "Copied". Failure swaps to the
 *                     ruled could-not-copy line and leaves the url selectable.
 *   Turn on / off     async-start with a definite completion surface. The
 *                     button reads "Working..." and is disabled while the
 *                     request is in flight -- NOT a tick, which would claim
 *                     the door had already moved. The confirmation is the
 *                     panel and the chip re-rendering into the new state, and
 *                     aria-live speaks the new state. Failure puts the
 *                     server's own plain sentence in #phone-mode-problem.
 *
 * Industry parity: VS Code's "Forward a Port" surface pairs a generated
 * address with a copy affordance and a state indicator, and it is the nearest
 * thing in the reference set to this. It is matched on the address-plus-copy
 * pattern and deliberately exceeded on two counts -- a scannable code, because
 * the key must never be typed, and an undismissable chip, because their
 * equivalent state lives in a panel the user can close and forget.
 */
(function () {
    'use strict';

    var COPIED_MS = 1200;

    var panel = null;
    var opener = null;
    var nonce = 0;
    /* True while Make a new key is asking its question (qrstep D4). */
    var resetAsking = false;
    var offAsking = false;

    function el(tag, props, kids) {
        var node = document.createElement(tag);
        Object.keys(props || {}).forEach(function (key) {
            if (key === 'text') { node.textContent = props[key]; return; }
            if (key === 'class') { node.className = props[key]; return; }
            node.setAttribute(key, props[key]);
        });
        (kids || []).forEach(function (kid) { if (kid) { node.appendChild(kid); } });
        return node;
    }

    /* The close glyph, drawn rather than typed: this file is edited and read in
     * a cp1252 console, and a multiplication sign does not survive that round
     * trip. It also matches the rest of the chrome, which is all line art. */
    function cross() {
        var ns = 'http://www.w3.org/2000/svg';
        var root = document.createElementNS(ns, 'svg');
        root.setAttribute('viewBox', '0 0 16 16');
        root.setAttribute('width', '11');
        root.setAttribute('height', '11');
        root.setAttribute('fill', 'none');
        root.setAttribute('stroke', 'currentColor');
        root.setAttribute('stroke-width', '1.7');
        root.setAttribute('stroke-linecap', 'round');
        root.setAttribute('aria-hidden', 'true');
        ['M3 3 13 13', 'M13 3 3 13'].forEach(function (d) {
            var path = document.createElementNS(ns, 'path');
            path.setAttribute('d', d);
            root.appendChild(path);
        });
        return root;
    }

    function text() {
        var state = window.PhoneMode && window.PhoneMode.get();
        return (state && state.text) || {};
    }

    // ------------------------------------------------------------- pieces

    function copyButton(id, value) {
        var words = text();
        var button = el('button', {
            id: id,
            type: 'button',
            class: 'pm-copy',
            'data-state': 'idle'
        });
        button.textContent = words.copy_label || 'Copy';
        button.addEventListener('click', function () {
            var done = function () {
                button.setAttribute('data-state', 'done');
                button.textContent = words.copied_label || 'Copied';
                if (window.PhoneMode) { window.PhoneMode.announce(words.copied_label || 'Copied'); }
                setTimeout(function () {
                    button.setAttribute('data-state', 'idle');
                    button.textContent = words.copy_label || 'Copy';
                }, COPIED_MS);
            };
            var failed = function () {
                button.setAttribute('data-state', 'failed');
                button.textContent = words.copy_failed_label || '';
                if (window.PhoneMode) { window.PhoneMode.announce(words.copy_failed_label || ''); }
            };
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(value).then(done, failed);
            } else {
                failed();
            }
        });
        return button;
    }

    /* Ids are passed whole, never assembled from fragments. An id built as
     * id + '-url' cannot be grepped for, so the selector inventory a browser
     * agent reads becomes a promise nothing in the source can be checked
     * against -- and tests/test_phonemode.py checks exactly that. */
    function urlRow(urlId, copyId, value) {
        var words = text();
        return el('div', { class: 'pm-url-row' }, [
            el('span', { class: 'pm-url-label', text: words.type_it_label || 'or type:' }),
            el('code', { id: urlId, class: 'pm-url', text: value }),
            copyButton(copyId, value)
        ]);
    }

    /* A code is for pointing ANOTHER device's camera at this screen. Read on
     * the phone itself (the server says so: at_this_pc is false), there is no
     * other device -- so the phone gets a plain line where the code was, and
     * the typed address below it stays (phoneparity-ui, addendum 1). */
    var ON_PHONE_THIS_PAGE = 'You are already on your phone -- bookmark this page to come back to it.';
    var ON_PHONE_LOOP_PAGE = 'You are already on your phone -- copy the address below into a new tab to open the loop page.';

    function onThePhone() {
        var state = window.PhoneMode && window.PhoneMode.get();
        return !!state && state.at_this_pc === false;
    }

    function codeBlock(qrId, which, hint) {
        var words = text();
        if (onThePhone()) {
            return el('p', {
                class: 'pm-hint pm-on-phone',
                'data-pm-on-phone': which,
                text: which === 'loop' ? ON_PHONE_LOOP_PAGE : ON_PHONE_THIS_PAGE
            });
        }
        var frame = el('div', { class: 'pm-qr' });
        var image = el('img', {
            id: qrId,
            alt: words.qr_alt || '',
            src: '/api/phonemode/qr?which=' + which + '&n=' + nonce
        });
        /* A code that did not draw must not leave a broken-image glyph where
         * the instruction was: the typed line below still works, and the panel
         * says so in the ruled sentence. */
        image.addEventListener('error', function () {
            frame.textContent = words.qr_missing || '';
        });
        frame.appendChild(image);
        return el('div', { class: 'pm-qr-row' }, [
            frame,
            el('div', {}, [el('p', { class: 'pm-hint', text: hint })])
        ]);
    }

    function setupSteps() {
        var words = text();
        return el('div', {}, [
            /* ONE sentence of what Tailscale is, and it is shown ONLY here --
             * to somebody who has not got it and is deciding whether to. Once
             * it is running, explaining it again is a line to read past. */
            el('p', {
                id: 'phone-mode-tailscale-what-it-is',
                class: 'pm-hint',
                text: words.tailscale_what_it_is || ''
            }),
            el('p', { class: 'pm-hint', text: words.setup_heading || '' }),
            el('ol', { class: 'pm-steps' }, [
                el('li', { text: words.setup_step_1 || '' }),
                el('li', { text: words.setup_step_2 || '' }),
                el('li', { text: words.setup_step_3 || '' })
            ]),
            el('a', {
                id: 'phone-mode-get-tailscale',
                class: 'pm-link',
                href: words.setup_link_url || '#',
                target: '_blank',
                rel: 'noopener noreferrer',
                text: words.setup_link_label || ''
            })
        ]);
    }

    /* >>> DOES THIS PC HAVE A DOOR THAT WORKS FROM ANYWHERE, RIGHT NOW? <<<
     *
     * READY, never installed. detect_tailscale distinguishes the two and the
     * difference is the whole rule: leading the panel with a code that cannot
     * work is worse than leading with the wifi code, because the person trusts
     * the one that is on top and takes it away with them.
     *
     * The url is checked too, and not as a belt: it is what the code and the
     * typed line are BUILT from, so leading on `ready` alone would put an
     * empty code and an empty address at the top of the panel the day
     * detection says ready with nothing to point at. */
    function leadsWithAnywhere(state) {
        var tailscale = state.tailscale || {};
        return !!(tailscale.ready && state.anywhere_url);
    }

    /* The lead block: ONE code, labelled for what it does rather than for the
     * network it uses.
     *
     * A Tailscale address reaches this PC ON THE HOME WIFI TOO, so a person who
     * has set it up never needs the wifi code again. Showing them both invites
     * them to bookmark the one that only works in one place -- which is exactly
     * the bookmark that fails on the train, a long way from the thing that
     * would explain it. */
    function anywhereLead(state) {
        var words = text();
        return el('section', { class: 'pm-section', id: 'phone-mode-anywhere' }, [
            el('h3', { class: 'pm-section-head', text: words.anywhere_lead_heading || '' }),
            codeBlock('phone-mode-anywhere-qr', 'anywhere', words.anywhere_lead_hint || ''),
            urlRow('phone-mode-anywhere-url', 'phone-mode-anywhere-copy', state.anywhere_url || ''),
            el('p', {
                id: 'phone-mode-anywhere-app-note',
                class: 'pm-hint',
                text: words.anywhere_app_note || ''
            })
        ]);
    }

    /* The wifi code, under a fold, for the common case the fold exists for: a
     * PC that has Tailscale and a phone that does not.
     *
     * A native <details>, so it is one tap and one press of Enter, it is
     * announced as a disclosure without any aria of ours, and it cannot get
     * out of step with a piece of state nobody is holding. Two taps from the
     * open panel to the code -- under a fold, never buried. */
    function wifiFold(state) {
        var words = text();
        var fold = el('details', { id: 'phone-mode-wifi-fold', class: 'pm-fold' });
        fold.appendChild(el('summary', {
            id: 'phone-mode-wifi-fold-summary',
            class: 'pm-fold-summary',
            text: words.wifi_fold_label || ''
        }));
        fold.appendChild(codeBlock('phone-mode-wifi-qr', 'wifi', words.wifi_hint || ''));
        fold.appendChild(
            urlRow('phone-mode-wifi-url', 'phone-mode-wifi-copy', state.wifi_url || '')
        );
        return fold;
    }

    function wifiSection(state) {
        var words = text();
        return el('section', { class: 'pm-section' }, [
            el('h3', { class: 'pm-section-head', text: words.wifi_heading || '' }),
            codeBlock('phone-mode-wifi-qr', 'wifi', words.wifi_hint || ''),
            urlRow('phone-mode-wifi-url', 'phone-mode-wifi-copy', state.wifi_url || '')
        ]);
    }

    function anywhereBody(state) {
        var words = text();
        var tailscale = state.tailscale || {};
        if (tailscale.installed && !tailscale.ready) {
            return el('p', {
                id: 'phone-mode-anywhere-signed-out',
                class: 'pm-hint',
                text: words.anywhere_signed_out || ''
            });
        }
        return el('div', { id: 'phone-mode-anywhere-setup' }, [setupSteps()]);
    }

    /* >>> THE THIRD CODE: the loop dashboard (slice phonemode-dash). <<<
     *
     * One switch, one key, two doors -- so this is a code and not a second
     * switch: there is nothing here for the person to turn on, because the
     * door was opened by the press they already made.
     *
     * EXACTLY ONE OF THE TWO HALVES RENDERS, and the server guarantees that by
     * never filling both fields (server/phonemode.py::state). A code is shown
     * when the loop door actually opened; when it did not, the server's own
     * plain sentence is shown INSTEAD, never beside a code. A dead code
     * somebody scans and gets nothing from is worse than no code -- they
     * cannot tell it from a broken camera, and they will try it again.
     *
     * When NEITHER is set, nothing at all is rendered. That is the case where
     * no attempt was made -- a PC whose phone mode is held open by the
     * launcher window -- and saying nothing is the only honest thing to say
     * about a door nobody tried to open. Silence, never a guess.
     */
    function loopSection(state) {
        var words = text();
        if (!state.loop_url && !state.loop_problem) { return null; }
        var kids = [el('h3', { class: 'pm-section-head', text: words.loop_heading || '' })];
        if (state.loop_url) {
            kids.push(codeBlock('phone-mode-loop-qr', 'loop', words.loop_hint || ''));
            kids.push(urlRow('phone-mode-loop-url', 'phone-mode-loop-copy', state.loop_url));
            /* What the SECOND door exposes. The panel's main warning is about
             * the IDE, the keys and the files; this names the loop's own
             * contents, because they are a different thing to lose and the
             * person is being asked to accept both from one press. */
            kids.push(el('p', {
                id: 'phone-mode-loop-reach',
                class: 'pm-hint',
                text: words.loop_reach || ''
            }));
        } else {
            kids.push(el('p', {
                id: 'phone-mode-loop-problem',
                class: 'pm-hint',
                text: state.loop_problem
            }));
        }
        return el('section', { class: 'pm-section', id: 'phone-mode-loop' }, kids);
    }

    function switchButton(state) {
        var words = text();
        var on = !!state.on;
        var busy = window.PhoneMode && window.PhoneMode.isBusy();
        var button = el('button', { id: 'phone-mode-switch-btn', type: 'button' });
        /* The state is on the element, not only in the label: while phone mode
         * is off this is the second of the two presses and the stylesheet
         * makes it the biggest thing on the panel. A button that changes size
         * with its own wording would need the stylesheet to read English. */
        button.setAttribute('data-state', on ? 'on' : 'off');
        button.textContent = busy ? (words.busy_label || 'Working...')
                                  : (on ? words.turn_off_label : words.turn_on_label) || '';
        if (busy || state.locked_by_launcher) { button.disabled = true; }
        button.addEventListener('click', function () {
            if (!window.PhoneMode) { return; }
            if (on && needsOffAsk()) {
                offAsking = true;
                render();
                focusById('phone-mode-off-cancel');
                return;
            }
            (on ? window.PhoneMode.turnOff() : window.PhoneMode.turnOn());
        });
        return button;
    }

    /* Off from the phone cuts that phone off, so the switch asks first --
     * inline, the same shape as Make a new key's question below, and the
     * caret lands on Cancel because a Yes cannot be undone from the phone
     * (SUPERVISOR ruling 2026-09-23). The question REPLACES the switch, so
     * there is one place to look. At the PC nothing is asked. */
    function needsOffAsk() {
        var pm = window.PhoneMode;
        return !!(pm && typeof pm.offNeedsAsk === 'function' && pm.offNeedsAsk());
    }

    function offAsk() {
        var words = window.PhoneMode.offAskWords();
        var yes = el('button', {
            id: 'phone-mode-off-confirm',
            type: 'button',
            class: 'pm-reset pm-reset--confirm'
        });
        yes.textContent = words.yes;
        yes.addEventListener('click', function () {
            offAsking = false;
            window.PhoneMode.turnOff({ confirmed: true });
            render();
        });
        var no = el('button', { id: 'phone-mode-off-cancel', type: 'button', class: 'pm-reset' });
        no.textContent = words.cancel;
        no.addEventListener('click', function () {
            offAsking = false;
            render();
            focusById('phone-mode-switch-btn');
        });
        return el('div', { class: 'pm-reset-ask', role: 'group', 'aria-labelledby': 'phone-mode-off-ask' }, [
            el('p', { id: 'phone-mode-off-ask', class: 'pm-reset-ask-text', text: words.ask }),
            el('div', { class: 'pm-reset-ask-buttons' }, [yes, no])
        ]);
    }

    /* Make a new key: change the lock without closing the door.
     *
     * Only rendered while phone mode is ON. While it is off there is no second
     * listener and the key opens nothing, so a reset there would be a control
     * with no effect wearing the clothes of a safety action -- and the OFF
     * panel is ruled to be three things and one button.
     *
     * It ASKS ONCE (qrstep D4). A new key breaks the phone's saved bookmark
     * and signs every phone out (tsguide2 D5), and the Tailscale guide's copy
     * of this button asks before it resets (phonelink D7): the same action
     * with the same consequence must not be one tap here and a question
     * there. The question, the yes and the cancel are the ruled words
     * (UI_TEXT reset_key_ask / reset_key_confirm_label /
     * reset_key_cancel_label), the same words the guide says. The question
     * REPLACES the button, so there is one place to look, and the caret moves
     * to it. Whether it is asking lives here, not in the state, so a state
     * change re-rendering the panel keeps the question open.
     * The completion surface is the ruled sentence, spoken on the live region
     * by phone-mode-toggle.js once the new state has arrived. */
    function focusById(id) {
        var node = document.getElementById(id);
        if (node) { node.focus(); }
    }

    function resetAsk() {
        var words = text();
        var yes = el('button', {
            id: 'phone-mode-reset-confirm',
            type: 'button',
            class: 'pm-reset pm-reset--confirm'
        });
        yes.textContent = words.reset_key_confirm_label || '';
        yes.addEventListener('click', function () {
            resetAsking = false;
            if (window.PhoneMode) { window.PhoneMode.resetKey(); }
            render();
        });
        var no = el('button', { id: 'phone-mode-reset-cancel', type: 'button', class: 'pm-reset' });
        no.textContent = words.reset_key_cancel_label || '';
        no.addEventListener('click', function () {
            resetAsking = false;
            render();
            focusById('phone-mode-reset-btn');
        });
        return el('div', { class: 'pm-reset-ask', role: 'group', 'aria-labelledby': 'phone-mode-reset-ask' }, [
            el('p', { id: 'phone-mode-reset-ask', class: 'pm-reset-ask-text', text: words.reset_key_ask || '' }),
            el('div', { class: 'pm-reset-ask-buttons' }, [yes, no])
        ]);
    }

    function resetButton(state) {
        var words = text();
        var busy = window.PhoneMode && window.PhoneMode.isBusy();
        if (resetAsking && !busy) { return resetAsk(); }
        var button = el('button', {
            id: 'phone-mode-reset-btn',
            type: 'button',
            class: 'pm-reset'
        });
        button.textContent = busy ? (words.busy_label || 'Working...')
                                  : (words.reset_key_label || '');
        if (busy) { button.disabled = true; }
        button.addEventListener('click', function () {
            resetAsking = true;
            render();
            focusById('phone-mode-reset-confirm');
        });
        return button;
    }

    // ------------------------------------------------------------- render

    function body(state) {
        var words = text();
        var on = !!state.on;
        var parts = [];

        if (on) {
            parts.push(el('p', { class: 'pm-warning', text: words.panel_warning || '' }));
            parts.push(el('p', { class: 'pm-quiet', text: words.panel_reach || '' }));
            if (state.locked_by_launcher && state.locked_note) {
                parts.push(el('p', { id: 'phone-mode-locked', class: 'pm-quiet', text: state.locked_note }));
            }
            if (leadsWithAnywhere(state)) {
                /* ONE code first, and the wifi one under a fold. */
                parts.push(anywhereLead(state));
                parts.push(wifiFold(state));
            } else {
                /* No door that works from anywhere yet, so the wifi code is the
                 * one that works and it leads. */
                parts.push(wifiSection(state));
                parts.push(el('section', { class: 'pm-section', id: 'phone-mode-anywhere' }, [
                    el('h3', { class: 'pm-section-head', text: words.anywhere_heading || '' }),
                    anywhereBody(state)
                ]));
            }
        } else {
            resetAsking = false;
            offAsking = false;
            /* >>> WHEN OFF, THIS PANEL IS THREE THINGS AND NOTHING ELSE: what
             * turning it on does, what it does not do, and one big button.
             * No codes, no addresses, no setup steps until it is ON. <<<
             *
             * Turning phone mode on is TWO PRESSES AND ONE DECISION (ruled
             * 2026-09-15). The toolbar opens this panel; the panel's button
             * opens the machine. The two presses are deliberate -- this switch
             * puts the IDE, the keys and the files on the wifi, and a stray
             * click on a toolbar must not be able to do that on its own -- so
             * the warning is the ONLY thing standing between them. Anything
             * else here would be one more line to read past on the way to the
             * button, and the warning would stop being what the person reads.
             */
            parts.push(el('p', { class: 'pm-warning', text: words.panel_warning || '' }));
            parts.push(el('p', { class: 'pm-quiet', text: words.panel_reach || '' }));
        }

        /* LAST of the sections and before the buttons. The IDE is what the
         * person pressed the switch for; the loop is the extra. Pushed only
         * when it rendered -- see loopSection -- so an absent loop costs the
         * panel no empty box and the reader no blank line to scan past. */
        var loop = on ? loopSection(state) : null;
        if (loop) { parts.push(loop); }

        var asking = on && offAsking && !(window.PhoneMode && window.PhoneMode.isBusy());
        parts.push(el('div', { class: 'pm-actions' }, [
            asking ? offAsk() : switchButton(state),
            on && !asking ? resetButton(state) : null
        ]));

        var problem = el('p', { id: 'phone-mode-problem', hidden: 'hidden' });
        if (state.problem) {
            problem.textContent = state.problem;
            problem.removeAttribute('hidden');
        }
        parts.push(problem);
        return parts;
    }

    function render() {
        if (!panel) { return; }
        var state = (window.PhoneMode && window.PhoneMode.get()) || { on: false, text: {} };
        var words = (state.text) || {};
        while (panel.firstChild) { panel.removeChild(panel.firstChild); }

        var close = el('button', {
            id: 'phone-mode-panel-close',
            type: 'button',
            class: 'pm-close',
            'aria-label': words.close_label || 'Close'
        });
        close.appendChild(cross());
        close.addEventListener('click', function () { hide(); });

        panel.appendChild(el('div', { class: 'pm-head' }, [
            el('h2', {
                id: 'phone-mode-panel-title',
                text: (state.on ? words.panel_title : words.panel_title_off) || ''
            }),
            close
        ]));
        body(state).forEach(function (part) { panel.appendChild(part); });
    }

    // ------------------------------------------------------------ opening

    function onKey(event) {
        if (event.key === 'Escape' && panel && !panel.hidden) {
            event.stopPropagation();
            hide();
        }
    }

    function onOutside(event) {
        if (!panel || panel.hidden) { return; }
        if (panel.contains(event.target)) { return; }
        if (opener && opener.contains(event.target)) { return; }
        hide();
    }

    function show(trigger) {
        opener = trigger || null;
        nonce += 1;
        panel.hidden = false;
        if (opener) { opener.setAttribute('aria-expanded', 'true'); }
        document.addEventListener('keydown', onKey, true);
        document.addEventListener('mousedown', onOutside, true);
        /* Opening re-reads the state, so Tailscale is detected now rather than
         * remembered from whenever the IDE started (decision 3). */
        if (window.PhoneMode) {
            window.PhoneMode.refresh().then(function () {
                render();
                var first = panel.querySelector('button, a, [tabindex]');
                if (first) { first.focus(); }
            });
        }
        render();
    }

    function hide() {
        if (!panel || panel.hidden) { return; }
        panel.hidden = true;
        resetAsking = false;
        offAsking = false;
        document.removeEventListener('keydown', onKey, true);
        document.removeEventListener('mousedown', onOutside, true);
        if (opener) {
            opener.setAttribute('aria-expanded', 'false');
            /* Focus goes back where it came from, or the person is left with
             * the caret nowhere after pressing Escape. */
            opener.focus();
        }
        opener = null;
    }

    window.PhoneModePanel = {
        show: show,
        hide: hide,
        toggle: function (trigger) {
            if (!panel) { return; }
            if (panel.hidden) { show(trigger); } else { hide(); }
        },
        isOpen: function () { return !!panel && !panel.hidden; }
    };

    document.addEventListener('DOMContentLoaded', function () {
        /* Built on the phone too (phoneparity, 2026-09-23): the phone reads
         * the same state, shows the same code and presses the same switch. */
        panel = el('div', {
            id: 'phone-mode-panel',
            role: 'dialog',
            'aria-modal': 'false',
            'aria-labelledby': 'phone-mode-panel-title',
            hidden: 'hidden'
        });
        document.body.appendChild(panel);
        if (window.PhoneMode) {
            window.PhoneMode.onChange(function () {
                nonce += 1;
                render();
            });
        }
        render();
    });
})();
