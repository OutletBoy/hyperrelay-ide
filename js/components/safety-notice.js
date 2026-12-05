// js/components/safety-notice.js
//
// The Safety Notice -- the small user-only note that a safety measure stopped,
// held, or reversed something (e2 design sec-2.3; census C4 / E4).
//
// WHAT THIS SURFACE IS FOR. Before it, a refused action was visible to the user
// only as the assistant saying something went wrong -- in the assistant's words,
// which are deliberately terse and rule-blind because the model must not learn
// which guard fired. So the person who owns the machine got LESS information
// about their own protections than they needed, precisely because the model got
// the right amount. This note closes that gap on the user's side of the wall.
//
// THE AESTHETIC DIRECTION, stated so a later edit can honour rather than guess
// it. It inherits the Security tab's: disciplined austerity, one loud register
// held back for the moment a protection is removed -- which is NOT this moment.
// A notice reports that a protection WORKED, so it is quiet by construction: a
// slate card, a lock glyph, muted body text, no rose and no alarm. Getting this
// wrong in the loud direction is not a taste error, it is a correctness one --
// an alarm-styled note every time the floor does its job trains the user to
// dismiss the surface unread, and then the one that matters goes unread too.
// Design sec-2.3 asks for SMALL and NON-OBNOXIOUS, and those are the words.
//
// TWO CASES, AND THE SECOND ONE IS THE HARDER DISCIPLINE.
//   * TOGGLEABLE -- the note ends in a link that opens Settings at the exact
//     control. Never a generic "see Settings": a pointer the user has to hunt
//     from is the same failure as no pointer, one step later.
//   * HARD FLOOR -- the note says plainly there is no switch, and renders NO
//     link at all. The temptation is to offer Settings anyway so the note feels
//     helpful; that is census E4's defect exactly, and E4's cost is not the one
//     dead click. It is that the user learns notices are not worth reading.
// The component keys on `toggleable` rather than on the anchor being truthy, so
// a toggleable notice that somehow arrives with an empty anchor paints no link
// instead of silently degrading into a floor claim that is false.
//
// WHY IT MOUNTS ON document.body. It is NOT a persisted content part -- that is
// the whole point of layer 6 -- so it cannot be rebuilt when the stream
// finalizes and re-renders the turn from saved parts. Anything mounted inside
// the streaming container would vanish at exactly the moment the user turned to
// read it. Its own host, outside that container, is what makes the note survive
// finalize and disappear on reload, which is the correct pair: a user-channel
// note, not history.
//
// SURVIVING THE TURN IS PART OF ARRIVING (e2-s2a-R1). Mounting outside the
// stream container is only half of it: the note also has to still be there when
// the user looks up. It expires on a long IDLE and on the dismiss control, and
// on nothing else -- no stream event, no turn boundary, no message send. The
// two halves answer the two ways a note fails to reach anyone: destroyed by the
// finalize, or gone before it was read.
//
// createElement + textContent throughout (sec-9: no structural innerHTML). The
// `summary` names a path the MODEL chose, so it is attacker-influenced string
// data on a safety surface; textContent is what makes markup in it inert.
// Tripwires: tests/sprint_epic_e2/test_e2_s2a_notice_sse_pipeline.py (pipeline)
// and tests/sprint_epic_e2/test_e2_s2a_r1_notice_reaches_the_user.js (the
// deep-link's outcome and the lifetime, driven against the shipping modal).

(function () {
    'use strict';

    var HOST_ID = 'safety-notice-host';

    // HOW LONG A NOTICE LIVES (e2-s2a-R1; LA-ratified 2026-08-06).
    //
    // The retired shape was a flat 12s auto-dismiss, and an ordinary reply
    // outran it on the smoke's FIRST run -- mount at t=26.6s, card gone at
    // t=39.0s, the turn it was explaining still streaming. That is the common
    // path, not an edge case, and its cost is precise: the terse refusal stays
    // in the transcript forever while the ONE surface that named the protection
    // and offered its switch expired before the user looked up.
    //
    // So the rule is now: the note persists until the user DISMISSES it, or
    // until a long stretch passes with no sign of anyone there. Nothing about
    // the stream, the turn boundary, or sending the next message clears it --
    // a user who reads slowly and types fast would otherwise still lose the
    // note, which is the same defect wearing a longer timer.
    //
    // FIVE MINUTES, and the number is chosen against both failure directions.
    // Downward it has to survive a slow turn plus the user finishing what they
    // were doing before they look at the card -- the observed turn was 39s, so
    // five minutes is roughly eight of them. Upward it has to stop a walked-away
    // session from accumulating a wall of stale cards for whoever comes back;
    // past a few minutes of nothing at all, the moment the note was explaining
    // has passed and the audit log is the durable record. It is an IDLE, not a
    // lifetime: any interaction restarts it, so the timer only ever runs out on
    // an empty chair.
    var IDLE_DISMISS_MS = 300000;

    // What counts as "someone is still here". Deliberately not `mousemove` --
    // a stray cursor drift is not a person reading, and a per-move reschedule
    // would keep every card alive off an idle mouse sitting on the page.
    var ACTIVITY_EVENTS = ['pointerdown', 'keydown'];

    // How long the deep-linked row stays marked once the eye has been sent to it.
    var TARGET_MARK_MS = 2400;

    // The bounded search for the anchored row after Settings opens.
    //
    // WHAT IT IS NO LONGER FOR (e2-s2a-R2). It used to be the whole timing
    // strategy: the render `switchTab` triggered was started and not awaited, so
    // the row did not exist when `open()` resolved and this poll waited for it.
    // That worked on a cold page and failed on every re-entry -- with the rows
    // still mounted from a previous visit, the poll's immediate try hit the
    // STALE nodes, and the real paint landed afterwards and discarded the
    // expansion, the scroll and the mark. The ordering is now guaranteed by the
    // promise chain instead (`open({tab})` resolves after the paint), so by the
    // time `_revealRow` runs, the fresh row is already there.
    //
    // WHY IT STAYS. It is now a bounded tolerance rather than the mechanism: a
    // future tab whose paint completes in more than one pass, or a render that
    // resolves before its last child is attached, degrades to a short wait here
    // instead of a silent miss. Counted in ATTEMPTS rather than wall-clock so
    // the wait is deterministic, and it costs nothing when the row is present on
    // the first try -- which, ordered correctly, is now every time.
    var REVEAL_ATTEMPTS = 80;
    var REVEAL_POLL_MS = 50;

    function _el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text != null) node.textContent = text;
        return node;
    }

    function _host() {
        var host = document.getElementById(HOST_ID);
        if (host) return host;
        host = document.createElement('div');
        host.id = HOST_ID;
        host.className = 'safety-notice-host';
        // A polite live region: the note reports something that already
        // happened, so it must not interrupt what the user is reading.
        host.setAttribute('role', 'status');
        host.setAttribute('aria-live', 'polite');
        host.setAttribute('aria-label', 'Safety notices');
        document.body.appendChild(host);
        return host;
    }

    // Bring the anchored row into view and mark it. Runs only once Settings is
    // open on the Security tab; retries while the tab is still painting.
    //
    // THE ADVANCED GROUP IS COLLAPSED BY DEFAULT, and that is the half a
    // half-fix leaves out: the row exists in the DOM the whole time, at zero
    // height, so "the row is present" and "the user can see it" are different
    // claims and only the second one is the affordance. The expansion goes
    // through the tab's OWN toggle button rather than writing display directly,
    // because the toggle also moves `aria-expanded` and the chevron -- setting
    // the style behind its back would leave a screen reader told the group is
    // still collapsed while it is open on screen.
    function _revealRow(anchor, attemptsLeft) {
        var row;
        try {
            row = document.querySelector('[data-security-class-row="' + anchor + '"]');
        } catch (e) {
            console.warn('[SafetyNotice] could not reach the control:', e);
            return;
        }
        if (!row) {
            if (attemptsLeft > 0) {
                setTimeout(function () {
                    _revealRow(anchor, attemptsLeft - 1);
                }, REVEAL_POLL_MS);
            } else {
                // Said out loud rather than swallowed. A deep-link that quietly
                // does nothing is precisely the defect this function replaces,
                // and silence is what made it survive to a live smoke.
                console.warn(
                    '[SafetyNotice] Settings opened but the control for '
                    + anchor + ' never appeared');
            }
            return;
        }
        try {
            var group = document.querySelector('[data-security-advanced-group]');
            var opener = document.querySelector('[data-security-advanced-toggle]');
            if (group && opener && group.style.display === 'none') opener.click();
            // settingslift S6: in Settings the reasons sit in Safety review's
            // "More options" fold. Opened through its own toggle, for the same
            // reason as above: the toggle also moves aria-expanded.
            var fold = typeof row.closest === 'function' ? row.closest('[data-more-body]') : null;
            if (fold && fold.hidden && fold.id) {
                var foldToggle = document.querySelector('[data-more-toggle][aria-controls="' + fold.id + '"]');
                if (foldToggle) foldToggle.click();
            }
            row.scrollIntoView({ block: 'center' });
            row.classList.add('safety-notice-target');
            setTimeout(function () {
                row.classList.remove('safety-notice-target');
            }, TARGET_MARK_MS);
        } catch (e) {
            console.warn('[SafetyNotice] could not reach the control:', e);
        }
    }

    // Opening Settings at the exact control. Two steps, and the second is the
    // one that makes this a deep-link rather than a pointer: open the Security
    // tab, then bring the named row into view and mark it so the eye lands on
    // it. The row key is the payload's `settings_anchor`, which IS the group id
    // the tab writes into data-security-class-toggle -- one string, one source.
    //
    // THE OPENER IS THE SHIPPED MODAL, AND THE TAB RIDES IN ITS ARGUMENT. Two
    // mechanisms were tried here before and both were measured landing nowhere:
    // `window.openSettingsTab` was called and defined in no file, and the
    // `window.renderSecurityTab` fallback painted the tab's rows into a modal it
    // never opened, on a tab it never switched to. `settingsModal.open({tab})`
    // is the one that works, and passing the tab as an ARGUMENT rather than
    // switching afterwards is not a style preference: the modal's own K5 comment
    // records that `switchTab` must run after `open()`'s parallel load resolves,
    // because the render it triggers reads a global that load sets. Hand-rolling
    // open-then-switch reopens that bug; the argument gets the order right by
    // construction.
    function _openSettingsAt(anchor) {
        var modal = window.settingsModal;
        if (!modal || typeof modal.open !== 'function') {
            console.warn('[SafetyNotice] Settings is unavailable; cannot open the control');
            return;
        }
        var opened;
        try {
            // Guarded the way the app's other cross-component opener guards it
            // (heartbeat-pin-ui), so a page where the modal has not been
            // constructed yet warns instead of throwing into a click handler.
            opened = modal.open({ tab: 'security' });
        } catch (e) {
            console.warn('[SafetyNotice] could not open Settings:', e);
            return;
        }
        Promise.resolve(opened).then(function () {
            _revealRow(anchor, REVEAL_ATTEMPTS);
        }, function (e) {
            console.warn('[SafetyNotice] Settings failed to open:', e);
        });
    }

    function _card(notice) {
        var card = _el('div', 'safety-notice');
        card.setAttribute('data-safety-notice', notice.feature_id || '');

        var glyph = _el('i', 'fa-solid fa-shield-halved safety-notice-glyph');
        glyph.setAttribute('aria-hidden', 'true');
        card.appendChild(glyph);

        var col = _el('div', 'safety-notice-body');
        col.appendChild(_el('div', 'safety-notice-title', notice.feature_name || ''));
        if (notice.summary) {
            col.appendChild(_el('div', 'safety-notice-summary', notice.summary));
        }

        if (notice.toggleable && notice.settings_anchor) {
            // The deep-link. A button rather than an anchor: it drives in-app
            // navigation, and an <a href="#..."> would put a dead fragment in
            // the address bar on a single-page surface.
            var link = _el('button', 'safety-notice-link',
                'Open the setting for this');
            link.type = 'button';
            link.setAttribute('aria-label',
                'Open the setting for ' + (notice.feature_name || 'this protection'));
            link.addEventListener('click', function () {
                _openSettingsAt(notice.settings_anchor);
            });
            col.appendChild(link);
        } else if (notice.floor_text) {
            col.appendChild(_el('div', 'safety-notice-floor', notice.floor_text));
        }
        card.appendChild(col);

        var close = _el('button', 'safety-notice-dismiss', '×');
        close.type = 'button';
        close.setAttribute('aria-label', 'Dismiss this notice');
        close.addEventListener('click', function () { _remove(card); });
        card.appendChild(close);

        return card;
    }

    // ---- lifetime bookkeeping ---------------------------------------------
    //
    // One entry per mounted card, each holding the idle timer that would
    // dismiss it. The list is what lets a single pair of document listeners
    // restart every live card's idle at once, instead of every card attaching
    // its own listeners and having to remember to detach them.
    var _liveCards = [];
    var _activityBound = false;

    function _restartIdle(entry) {
        if (entry.timer) clearTimeout(entry.timer);
        entry.timer = setTimeout(function () { _remove(entry.card); }, IDLE_DISMISS_MS);
    }

    function _forget(card) {
        for (var i = 0; i < _liveCards.length; i += 1) {
            if (_liveCards[i].card === card) {
                if (_liveCards[i].timer) clearTimeout(_liveCards[i].timer);
                _liveCards.splice(i, 1);
                return;
            }
        }
    }

    // Bound once, on the first notice of the session, and left bound. Two
    // listeners for the life of the page is cheaper than attach/detach churn
    // around a surface that appears in bursts, and with no live cards the
    // handler walks an empty list.
    function _bindActivity() {
        if (_activityBound) return;
        _activityBound = true;
        ACTIVITY_EVENTS.forEach(function (name) {
            document.addEventListener(name, function () {
                for (var i = 0; i < _liveCards.length; i += 1) {
                    _restartIdle(_liveCards[i]);
                }
            }, true);
        });
    }

    function _remove(card) {
        _forget(card);
        if (!card || !card.parentNode) return;
        card.classList.add('safety-notice-leaving');
        // Matches the leave transition in safety-notice.css. If the stylesheet
        // never loaded the class is inert and this is just a short delay.
        setTimeout(function () {
            if (card.parentNode) card.parentNode.removeChild(card);
        }, 180);
    }

    var SafetyNotice = {
        // The single entry point the stream controller calls. Never throws into
        // the stream loop: a render failure must cost the user this one note and
        // nothing else.
        show: function (notice) {
            try {
                if (!notice || !notice.feature_id) return null;
                var card = _card(notice);
                _host().appendChild(card);
                // Next frame, so the enter transition has a state to leave from.
                requestAnimationFrame(function () {
                    card.classList.add('safety-notice-in');
                });
                var entry = { card: card, timer: null };
                _liveCards.push(entry);
                _restartIdle(entry);
                _bindActivity();
                return card;
            } catch (e) {
                console.warn('[SafetyNotice] render failed:', e);
                return null;
            }
        },

        // Drops every card at once. NOT wired to anything in the stream or turn
        // lifecycle, and it must stay that way -- a turn boundary clearing the
        // notices is the retired 12s dismiss in a different costume. It exists
        // for a session teardown and for tests.
        clear: function () {
            while (_liveCards.length) _forget(_liveCards[0].card);
            var host = document.getElementById(HOST_ID);
            if (host) host.textContent = '';
        },
    };

    if (typeof window !== 'undefined') {
        window.SafetyNotice = SafetyNotice;
    }
})();
