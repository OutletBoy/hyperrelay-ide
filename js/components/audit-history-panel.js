// js/components/audit-history-panel.js
// Approval-surface T3 -- the confinement DECISION-HISTORY panel: a persistent
// history button that opens a session-scoped list of what the confinement layer
// decided, what the USER decided about it, and every grant either one produced.
//
// WHY IT IS ALWAYS VISIBLE. The sibling active-grants chip correctly hides at
// zero standing grants -- there is nothing to revoke. But "nothing standing" is
// exactly the moment a user asks what happened: a consumed once-grant leaves NO
// chip and DOES leave history. So this affordance never hides. The asymmetry
// between the two controls is deliberate, not an oversight.
//
// DECISIONS, not every recorded row. Natively-safe SAFE_AUTO rows (an
// allowlisted tool, `promoted` unset) are filtered out at the render seam --
// they are the bulk of the stream and none of them is a decision. This mirrors
// AuditLog.digest(), which excludes that same row shape on purpose; promoted
// SAFE_AUTO rows DO render, because "what autonomy enabled" is the signal.
//
// Views over canonical state (ADR-026): the panel holds NO local cache. It
// re-fetches GET /api/engine-rebuild/audit on EVERY open, so what it shows is
// the on-disk stream, never a snapshot that silently ages. Call volume is
// user-gesture cadence (one fetch per open), not a poll loop.
//
// Untrusted at the DOM sink (lens 3): `reason` and `resolved_path` are
// model/tool-derived (they were token-shape-scrubbed at WRITE time, which is a
// credential guard, NOT an HTML guard). Every value is inserted via
// textContent; only static scaffolding uses createElement. Nothing on this
// surface round-trips through innerHTML.
//
// Two row SCHEMAS arrive in one list (AuditLog): `record` rows (tier /
// promoted / reason / resolved_path / decision_outcome) and `record_tamper`
// rows (event / entries -- NO tier at all). Every read below is field-keyed and
// defensive; a row shape this file has never seen must degrade to a plain row,
// never blank the list.
//
// Classic IIFE global (window.AuditHistoryPanel) mounted at DOMContentLoaded,
// mirroring active-grants-indicator.js. Deliberately NOT an ES module: the
// pattern it mirrors is wired entirely in index.html.
(function () {
    'use strict';

    var AUDIT_ENDPOINT = '/api/engine-rebuild/audit';
    var HEAD_COPY = 'Decisions and grants this session';
    var EMPTY_COPY = 'No decisions recorded this session.';
    // D1(e): the panel used to render EMPTY_COPY for BOTH "this session decided
    // nothing" and "no session id could be resolved". That single string is why a
    // CRITICAL failure read as ordinary behaviour for a whole slice -- the panel
    // told the user nothing had happened while the server held every decision.
    // Two facts, two sentences. This one names the state and the way out of it,
    // and never says "no decisions".
    //
    // EM-DASH SWEEP 2026-07-26: it was "No active session — start a chat and take
    // an action." The two clauses were always two facts; the dash was doing the
    // work a period does, and on this surface the character is now banned
    // outright (tests/test_approval_steer_vocabulary.js group 7). "Two facts, two
    // sentences" above was the intent all along -- it now reads that way too.
    var UNRESOLVED_COPY = 'No active session. Start a chat and take an action.';
    var LOADING_COPY = 'Reading the session record...';
    var NO_REASON_COPY = 'No reason was recorded for this entry.';

    var _btn = null, _panel = null, _open = false, _loading = false, _entries = [];
    // Whether the LAST fetch went out without a resolvable session id. Read only
    // by the empty-state branch, and captured at fetch time rather than at render
    // time so the copy describes the request that produced this list.
    var _unresolved = false;

    // The live session id, or '' when none can be resolved. ONE resolution rule,
    // shared with active-grants-indicator.js, living in session-identity.js --
    // this file no longer carries its own copy. The duplicated two-source version
    // that used to sit here is exactly what made DEFECT-1 hit both surfaces at
    // once. Guarded so a load-order regression degrades to unresolved instead of
    // throwing on every open.
    function _sessionId() {
        var si = window.HRSessionIdentity;
        return (si && typeof si.resolve === 'function') ? si.resolve() : '';
    }

    // D4 -- the identity the page has had since the turn was POSTed, used when
    // no session id can be resolved. These are the SAME two globals
    // js/services/interaction-mode.js feeds to the /set-mode route's identity
    // fallback, read the same way; this surface is not inventing a second idea
    // of "which chat am I in".
    function _currentChat() {
        try { return window.currentChat ? String(window.currentChat) : ''; } catch (_) { return ''; }
    }

    function _currentAgentId() {
        try { return window.activeAgentId ? String(window.activeAgentId) : ''; } catch (_) { return ''; }
    }

    // -- the badge vocabulary --------------------------------------------------
    //
    // ONE badge per token the backend actually emits (read at source:
    // agent_runner.py's decision branches + confinement/audit_hooks.py). The
    // scope tokens deliberately do NOT collapse into a single "approved" --
    // "just this once" and "remembered for the project" are different consents,
    // and flattening them here would erase the exact distinction the T2 card
    // modifier exists to make. Every badge is icon + TEXT, never colour alone.
    //
    // EM-DASH SWEEP 2026-07-26: the once badge was "approved — once". Removing the
    // dash makes `approved` a strict prefix of a SECOND badge in this map (it was
    // already a prefix of "approved + session"), so the exact-match rule stated
    // below for the refusal family now covers the approval family too: an
    // includes("approved") check matches THREE of these badges.
    var _OUTCOME_BADGES = {
        'accepted': { text: 'approved', cls: 'ahp-badge-approved', icon: 'fa-solid fa-check' },
        'accepted:once': { text: 'approved once', cls: 'ahp-badge-approved', icon: 'fa-solid fa-check' },
        'accepted:session': { text: 'approved + session', cls: 'ahp-badge-remembered', icon: 'fa-solid fa-clock' },
        'accepted:project': { text: 'approved + project', cls: 'ahp-badge-remembered', icon: 'fa-solid fa-thumbtack' },
        'denied': { text: 'denied', cls: 'ahp-badge-denied', icon: 'fa-solid fa-ban' },
        // D3: the user clicked a button that says "Deny with instructions", so this
        // column must not report a word they never chose. `denied` and
        // `denied with instructions` read as ONE refusal family with two members:
        // both refused the call, one added direction. The SERVER token is still
        // `steered` (agent_runner.py) -- the key below is unchanged, only the
        // display text moved, so nothing that reads the stored history is affected.
        //
        // Copy pass 2026-07-25: the dash is gone (it was "denied — with instruction")
        // and "instruction" is now PLURAL, matching the button word for word. The dash
        // went for the same reason it went from the button -- it carried the grammar,
        // and a thin mark is the first thing a font, a zoom level, or an eye drops.
        //
        // NOTE for anyone asserting on this column: the two texts are still
        // PREFIX-RELATED, so a containment check on "denied" matches BOTH and
        // false-passes. Compare badge text EXACTLY.
        'steered': { text: 'denied with instructions', cls: 'ahp-badge-steered', icon: 'fa-solid fa-pen' },
        'interrupted': { text: 'interrupted', cls: 'ahp-badge-interrupted', icon: 'fa-solid fa-hand' },
        // Its own row class as well as its own badge: no card was ever shown for
        // this grant -- the user named the path in their message, and pointing
        // IS the grant (spec Half A2). Reading it as a click the user made would
        // be the inverse of the confusion this panel exists to fix.
        'granted:pointed': {
            text: 'granted by pointing',
            cls: 'ahp-badge-pointed',
            icon: 'fa-solid fa-hand-point-right',
            rowClass: 'ahp-row-pointed',
        },
    };

    var _CARD_SHOWN = { text: 'card shown', cls: 'ahp-badge-card', icon: 'fa-solid fa-question' };
    // The wording is the one the product ALREADY uses for this exact count:
    // mode-exit-digest.js renders "<n> auto-ran (would have asked)", and
    // AuditLog.digest's docstring names that string as the established UI label
    // for the promoted-SAFE_AUTO rows it deliberately keeps. Two labels for one
    // meaning is how a vocabulary rots, so this surface says what that one says.
    var _AUTO_PROMOTED = {
        text: 'auto-ran (would have asked)', cls: 'ahp-badge-auto', icon: 'fa-solid fa-bolt',
    };
    var _BLOCKED = { text: 'blocked', cls: 'ahp-badge-blocked', icon: 'fa-solid fa-shield-halved' };
    var _TAMPER = { text: 'tamper reverted', cls: 'ahp-badge-tamper', icon: 'fa-solid fa-rotate-left' };
    var _REMEMBERED = { text: 'remembered', cls: 'ahp-badge-remembered', icon: 'fa-solid fa-bookmark' };
    var _RECORDED = { text: 'recorded', cls: 'ahp-badge-other', icon: 'fa-solid fa-circle-info' };

    function _badgeFor(e) {
        if (!e || typeof e !== 'object') return _RECORDED;
        // record_tamper rows are keyed by `event` and carry no tier at all.
        if (e.event) return _TAMPER;
        var outcome = e.decision_outcome;
        if (outcome) {
            var known = _OUTCOME_BADGES[outcome];
            if (known) return known;
            // Forward compatibility: a token this build has never seen SHOWS
            // ITSELF rather than silently becoming "card shown". A history that
            // quietly mislabels an unknown decision is worse than one that says
            // a word the reader has to look up.
            return { text: String(outcome), cls: 'ahp-badge-other', icon: 'fa-solid fa-circle-info' };
        }
        // A grant-application row (`_apply_grant_on_accept`) is ASK_USER with no
        // decision_outcome, so the ASK_USER branch below would call it "card
        // shown" -- but it is the CONSEQUENCE of a card, not a second card.
        // AuditLog.digest already draws exactly this line (it excludes
        // grant_applied rows from its card count, R1-a); the panel matches it.
        if (e.grant_applied) return _REMEMBERED;
        if (e.tier === 'BLOCK') return _BLOCKED;
        // Only PROMOTED SAFE_AUTO rows ever reach this line: _isDecisionRow
        // filters the natively-safe ones out at the render seam, so there is no
        // "auto-ran" badge for a plain allowlisted read -- that row has no badge
        // because it has no row. (Sole call site: _renderRow, from the filtered
        // list in _renderPanel.)
        if (e.tier === 'SAFE_AUTO') return _AUTO_PROMOTED;
        if (e.tier === 'ASK_USER') return _CARD_SHOWN;
        return _RECORDED;
    }

    // -- what counts as a DECISION ---------------------------------------------
    //
    // `_audit_record` fires on essentially every dispatched tool
    // (tool_dispatcher.py) and every allowlisted tool classifies as
    // tier=SAFE_AUTO with `promoted` unset (permission_engine.py), so rendering
    // the delivered list verbatim buries the handful of rows this panel exists
    // to show under every routine file read of the session.
    //
    // The exclusion is NOT a policy invented here: AuditLog.digest() already
    // drops exactly this row shape, by docstring and on purpose ("Natively-safe
    // reads are excluded on purpose"). Filtering makes the panel agree with the
    // count the product already shows the user, rather than adding a second,
    // silently-diverging idea of what a decision is.
    //
    // PROMOTED SAFE_AUTO rows STAY: those are "what autonomy enabled" -- actions
    // that WOULD have asked in a lower mode -- which is the signal, not the
    // noise. The discrimination is on `promoted`, never on tier alone.
    function _isDecisionRow(e) {
        if (!e || typeof e !== 'object') return true;   // unknown shape -> show it
        return !(e.tier === 'SAFE_AUTO' && !e.promoted);
    }

    // -- reviewer status -------------------------------------------------------
    //
    // Rendered ONLY where an A3 consult actually ran. `a3_consult_status`
    // distinguishes "no consult happened" (not_in_band / disabled /
    // marker_free_skipped) from "a consult was attempted and failed"
    // (failed_after_failover:<kind> / advisory_failed:<kind>) -- the whole point
    // of ADR-064 dec 3. A row where no reviewer was ever spent says nothing at
    // all, rather than implying an absent review was a negative one.
    function _reviewerTextFor(e) {
        if (!e || e.event) return '';
        if (e.a3_verdict) return 'reviewed: ' + String(e.a3_verdict);
        var status = e.a3_consult_status;
        if (typeof status === 'string'
            && (status.indexOf('failed_after_failover') === 0 || status.indexOf('advisory_failed') === 0)) {
            return 'reviewer unavailable';
        }
        return '';
    }

    function _timeOf(e) {
        var ts = e && e.ts;
        if (!ts) return '';
        try {
            var d = new Date(ts);
            if (isNaN(d.getTime())) return String(ts);
            return d.toLocaleTimeString();
        } catch (_) {
            return String(ts);
        }
    }

    // The short action label. `resolved_path` is the host (egress) or path
    // (reach) the verdict was about; a tamper row names the first restored path
    // instead, since it has no resolved_path of its own.
    function _targetOf(e) {
        if (!e) return '';
        if (e.resolved_path) return String(e.resolved_path);
        if (e.event && Array.isArray(e.entries) && e.entries.length && e.entries[0]) {
            var first = e.entries[0].path;
            var more = e.entries.length - 1;
            return String(first || '') + (more > 0 ? ' (+' + more + ' more)' : '');
        }
        return '';
    }

    function _reasonOf(e) {
        if (e && e.reason) return String(e.reason);
        if (e && e.event) {
            var paths = (Array.isArray(e.entries) ? e.entries : [])
                .map(function (x) { return (x && x.path) ? String(x.path) : ''; })
                .filter(Boolean);
            return 'A protected file was modified and restored: ' + (paths.join(', ') || '(no path recorded)');
        }
        return NO_REASON_COPY;
    }

    // -- construction ----------------------------------------------------------

    function _ensureButton() {
        if (_btn) return _btn;
        var root = document.getElementById('audit-history-root');
        if (!root) return null;
        _btn = document.createElement('button');
        _btn.type = 'button';
        _btn.id = 'audit-history-btn';
        _btn.className = 'ahp-btn';
        _btn.setAttribute('aria-haspopup', 'dialog');
        _btn.setAttribute('aria-expanded', 'false');
        _btn.setAttribute('aria-label', 'Decision history');
        _btn.title = 'Decision history -- what was decided, and what it remembered';
        // NOT hidden, ever: see the file header. There is no count on this chip
        // for the same reason -- an empty history is still worth opening.
        var icon = document.createElement('i');
        icon.className = 'fa-solid fa-clock-rotate-left';
        icon.setAttribute('aria-hidden', 'true');
        // Copy pass 2026-07-25: a VISIBLE name, for the same reason the grants chip
        // beside it gained one -- two adjacent icon-only controls on the security
        // surface could only be told apart by shape. One word, matching that chip's
        // treatment exactly so the pair still reads as siblings. The aria-label above
        // stays the longer spoken name.
        var label = document.createElement('span');
        label.className = 'ahp-label';
        label.textContent = 'History';
        _btn.appendChild(icon);
        _btn.appendChild(label);
        _btn.addEventListener('click', _toggle);
        root.appendChild(_btn);
        return _btn;
    }

    function _ensurePanel() {
        if (_panel) return _panel;
        _panel = document.createElement('div');
        _panel.id = 'audit-history-panel';
        _panel.className = 'ahp-panel';
        _panel.setAttribute('role', 'dialog');
        _panel.setAttribute('aria-label', HEAD_COPY);
        _panel.hidden = true;
        document.body.appendChild(_panel);
        return _panel;
    }

    function _renderRow(e) {
        var badge = _badgeFor(e);
        var row = document.createElement('div');
        row.className = 'ahp-row' + (badge.rowClass ? ' ' + badge.rowClass : '');

        // The whole summary line IS the expand control, so it is one tab stop
        // and one Enter/Space activation -- no separate chevron to hunt for.
        var main = document.createElement('button');
        main.type = 'button';
        main.className = 'ahp-row-main';
        main.setAttribute('aria-expanded', 'false');

        var time = document.createElement('span');
        time.className = 'ahp-time';
        time.textContent = _timeOf(e);

        var tool = document.createElement('span');
        tool.className = 'ahp-tool';
        tool.textContent = (e && e.tool_name) ? String(e.tool_name) : '';

        var badgeEl = document.createElement('span');
        badgeEl.className = 'ahp-badge ' + badge.cls;
        var badgeIcon = document.createElement('i');
        badgeIcon.className = badge.icon;
        badgeIcon.setAttribute('aria-hidden', 'true');
        var badgeText = document.createElement('span');
        badgeText.className = 'ahp-badge-text';
        badgeText.textContent = badge.text;   // paired with the icon: never colour alone
        badgeEl.appendChild(badgeIcon);
        badgeEl.appendChild(badgeText);

        main.appendChild(time);
        main.appendChild(tool);
        main.appendChild(badgeEl);

        var targetText = _targetOf(e);
        if (targetText) {
            var target = document.createElement('span');
            target.className = 'ahp-target';
            target.textContent = targetText;   // untrusted (model-influenced) -> textContent
            main.appendChild(target);
        }

        var reviewerText = _reviewerTextFor(e);
        if (reviewerText) {
            var reviewer = document.createElement('span');
            reviewer.className = 'ahp-reviewer';
            reviewer.textContent = reviewerText;
            main.appendChild(reviewer);
        }

        main.addEventListener('click', function () { _toggleDetail(row, main, e); });
        row.appendChild(main);
        return row;
    }

    // The detail is BUILT ON FIRST EXPAND, not rendered hidden. Two reasons:
    // the reason text is the longest untrusted string on the surface and there
    // is no point paying for it on rows nobody opens, and "absent until asked
    // for" is a state a test can distinguish from "present but styled away" --
    // which a display-toggle alone is not.
    function _toggleDetail(row, main, e) {
        var detail = row.querySelector('.ahp-detail');
        if (detail) {
            var opening = detail.hidden === true;
            detail.hidden = !opening;
            main.setAttribute('aria-expanded', opening ? 'true' : 'false');
            return;
        }
        detail = document.createElement('div');
        detail.className = 'ahp-detail';
        var reason = document.createElement('p');
        reason.className = 'ahp-reason';
        reason.textContent = _reasonOf(e);   // untrusted (model/tool-derived) -> textContent
        detail.appendChild(reason);
        row.appendChild(detail);
        main.setAttribute('aria-expanded', 'true');
    }

    function _renderPanel() {
        var panel = _ensurePanel();
        panel.innerHTML = '';   // clear (no data in this string -- structure below is createElement)

        var head = document.createElement('div');
        head.className = 'ahp-head';
        // The header states the panel's SCOPE plainly, so a pointed grant and a
        // clicked approval never read as the same kind of event (spec Half A2).
        head.textContent = HEAD_COPY;
        panel.appendChild(head);

        if (_loading) {
            var loading = document.createElement('div');
            loading.className = 'ahp-empty';
            loading.textContent = LOADING_COPY;
            panel.appendChild(loading);
            return;
        }

        // The one filtering seam. It DROPS rows (natively-safe reads) and never
        // reorders them -- delivered order survives, because the route is the
        // only ordering authority.
        var visible = _entries.filter(_isDecisionRow);

        if (!visible.length) {
            var empty = document.createElement('div');
            empty.className = 'ahp-empty';
            // TWO facts, never one string (D1(e)). "I could not tell which session
            // is current" and "this session decided nothing" are different things,
            // and conflating them is what let DEFECT-1 hide: a user reading "no
            // decisions recorded" had no way to know the panel had simply lost the
            // session id while the server held the whole record.
            //
            // Everything else still lands on the quiet line -- an empty session,
            // a session of nothing but routine reads, an unbound or unreadable
            // audit log, a dropped connection. The panel never errors the chat,
            // never blocks (lens 6), and never paints a header over a void.
            empty.textContent = _unresolved ? UNRESOLVED_COPY : EMPTY_COPY;
            panel.appendChild(empty);
            return;
        }

        var list = document.createElement('div');
        list.className = 'ahp-list';
        // Rendered in DELIVERED order. The route already returns newest-first
        // (AuditLog.entries reads the file in reverse); re-sorting here would be
        // a second, silently-diverging ordering authority.
        visible.forEach(function (e) { list.appendChild(_renderRow(e)); });
        panel.appendChild(list);
    }

    // D2 (the clamp) and 4b (the tracking) both live in the SHARED anchor now:
    // js/components/viewport-anchor.js. This file no longer carries its own copy
    // of either -- the sibling grants panel used to carry a near-identical
    // positioner with a DIFFERENT bug (no clamp at all), which is the two-copies
    // shape session-identity.js was extracted to end.
    //
    // What the shared module keeps true here: the panel's RIGHT edge stays inside
    // the viewport gutter, because the outcome badge column IS this panel's
    // contract and it sits on that edge; and the offsets are re-computed while
    // the panel is OPEN, because a panel positioned once holds a coordinate the
    // layout has already moved away from (measured: 684.1px adrift after a widen).
    //
    // Guarded like _sessionId() above: a load-order regression degrades to an
    // unpositioned panel rather than throwing on every open. index.html pins the
    // anchor before this file, and that pin is the whole dependency graph.
    function _anchor() {
        var a = window.HRViewportAnchor;
        return (a && typeof a.attach === 'function') ? a : null;
    }

    // The live detach for the open panel's resize tracking, or null when closed.
    var _untrack = null;

    function _open_() {
        var panel = _ensurePanel();
        // Drop the previous open's rows BEFORE painting: showing a stale list
        // while the fresh one is in flight is the cache this panel refuses to be.
        _entries = [];
        _loading = true;
        _renderPanel();
        // UNHIDE BEFORE POSITIONING (D2). `hidden` collapses the element, so a
        // panel positioned while still hidden measures 0 wide -- and a 0-width
        // panel makes the right-edge clamp a no-op, which is the defect it exists
        // to fix. Both statements are in the same synchronous block, so no frame
        // is painted at the unclamped offset.
        panel.hidden = false;
        // Positions NOW and stays subscribed to the window for as long as the
        // panel is open (4b). The detach is held so _close can guarantee nothing
        // idles once the panel is shut.
        var anchor = _anchor();
        var btn = _ensureButton();
        if (anchor && btn) _untrack = anchor.attach(btn, panel);
        _open = true;
        if (_btn) _btn.setAttribute('aria-expanded', 'true');
        document.addEventListener('mousedown', _onDocMouseDown, true);
        document.addEventListener('keydown', _onKeydown, true);
        refresh();   // fetch-on-open, every time (ADR-026)
    }

    function _close() {
        if (_panel) _panel.hidden = true;
        _open = false;
        if (_btn) _btn.setAttribute('aria-expanded', 'false');
        // Every listener this open added comes off here. The window subscription
        // is in the same list as the document ones on purpose: it is the one that
        // used not to exist, and "attached on open, gone on close" is the whole
        // contract -- a tracker that survived close would keep writing offsets
        // onto a hidden element for the rest of the session.
        if (_untrack) { _untrack(); _untrack = null; }
        document.removeEventListener('mousedown', _onDocMouseDown, true);
        document.removeEventListener('keydown', _onKeydown, true);
    }

    function _toggle() { if (_open) _close(); else _open_(); }

    function _onDocMouseDown(e) {
        if (!_open) return;
        if (_panel && _panel.contains(e.target)) return;
        if (_btn && _btn.contains(e.target)) return;   // the button toggles itself
        _close();
    }

    function _onKeydown(e) {
        if (_open && e.key === 'Escape') {
            e.preventDefault();
            _close();
            if (_btn && _btn.focus) _btn.focus();   // return focus to the trigger
        }
    }

    // Public: re-read the canonical stream and repaint. Called on every open.
    function refresh() {
        var sid = _sessionId();
        var chat = _currentChat();
        // Captured HERE, not at render time: this flag describes the request that
        // produced the list about to be rendered. The fetch still goes out on an
        // unresolved id -- the route answers an empty session id with an empty
        // stream, so the shape of the response is unchanged and ADR-026's
        // fetch-on-every-open contract is untouched. What changes is only WHICH
        // sentence the empty state is allowed to say.
        //
        // D4: "no session id" stopped meaning "no session". A fresh bypass/auto
        // turn never publishes an id (no session-start event, no approval card),
        // yet the chat it is running in is known -- and the SERVER can resolve
        // that chat to the very id the writer used. So the panel is genuinely
        // unresolvable only when it has NEITHER. With a chat in hand an empty
        // list is the honest quiet case, not a lost identity.
        _unresolved = !sid && !chat;
        // ONE identity per request, never both: an explicit session_id wins
        // server-side, so sending a chat alongside it could only ever be a
        // second opinion the route is required to ignore.
        var params;
        if (sid) {
            params = 'session_id=' + encodeURIComponent(sid);
        } else if (chat) {
            // The server resolves this through the SAME _resolve_session_id the
            // write path keys on (stream_request_parser.py). The client does not
            // reproduce that transform -- the id is a server-minted chat_uuid it
            // has no way to know, and a second implementation of the lookup is
            // exactly what session_ids.py exists to prevent.
            params = 'chat=' + encodeURIComponent(chat);
            var agentId = _currentAgentId();
            // Only when actually known: _resolve_session_id owns the "default"
            // agent fallback, and guessing it here would be a second place for
            // that default to drift from the writer's.
            if (agentId) params += '&agent_id=' + encodeURIComponent(agentId);
        } else {
            params = 'session_id=';   // nothing to ask about; the pre-D4 shape
        }
        var url = AUDIT_ENDPOINT + '?' + params;
        return fetch(url, { method: 'GET' }).then(function (res) {
            return (res && res.ok) ? res.json() : { entries: [] };
        }).then(function (data) {
            _entries = (data && Array.isArray(data.entries)) ? data.entries : [];
            _loading = false;
            if (_open) _renderPanel();
        }).catch(function (err) {
            // An unbound audit log, a dropped connection, a malformed body: all
            // land on the empty state. History is an aid, never a gate.
            console.error('[AuditHistory] fetch error:', err);
            _entries = [];
            _loading = false;
            if (_open) _renderPanel();
        });
    }

    function _init() { _ensureButton(); }   // no fetch at init: the button never shows a count

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _init);
    else _init();

    window.AuditHistoryPanel = { refresh: refresh, open: _open_, close: _close };
})();
