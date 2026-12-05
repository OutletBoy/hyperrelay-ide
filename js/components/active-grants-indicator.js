// js/components/active-grants-indicator.js
// T1-e1 T5 (rider 1) -- the persistent active-grants indicator: a small chip
// showing the live grant count, click-opening a panel that lists PATH grants and
// HOST grants as ONE surface (the two-store fork is invisible to the user), each
// with one-click Revoke.
//
// Views over canonical state (ADR-026): the panel NEVER caches a local grant
// list -- it re-fetches GET /api/engine-rebuild/grants on mount, on open, after
// every revoke, and whenever a scope-button grant fires (the approval card calls
// refresh()). Call volume is user-gesture cadence (open / revoke / grant clicks),
// NOT a poll loop, so the per-call egress roster reload (rider 3) is negligible
// and needs no cache.
//
// Untrusted at the DOM sink (lens 3): every grant target (a model-influenced path
// or host) is inserted via textContent; only static scaffolding uses createElement.
// IIFE global mounted at DOMContentLoaded, mirroring mode-control-hub.js.
(function () {
    'use strict';

    var GRANTS_ENDPOINT = '/api/engine-rebuild/grants';
    var REVOKE_ENDPOINT = '/api/engine-rebuild/grants/revoke';
    var REVOKE_NOT_SAVED = 'That permission was not removed. Try again.';

    var _chip = null, _panel = null, _open = false, _grants = [];

    // The live session id, or '' when none can be resolved. ONE resolution rule,
    // shared with audit-history-panel.js, living in session-identity.js -- this
    // file no longer carries its own copy. The duplicated two-source version that
    // used to sit here went blind on the Rebuild transport the moment an approval
    // card resolved, so the chip read 0 and hid itself while a session grant was
    // live server-side (the DEFECT-1 corollary). Guarded so a load-order
    // regression degrades to '' instead of throwing on every refresh.
    //
    // Empty stays exactly as meaningful as before: the route then returns only the
    // session-independent PROJECT grants. This chip deliberately gets NO
    // unresolved state of its own -- `chip.hidden = n === 0` means a hidden
    // element cannot carry a message, and there is genuinely nothing to count.
    // The always-visible history panel is the honest signal-bearer for both
    // surfaces; that asymmetry is the same one the history button already keeps.
    function _sessionId() {
        var si = window.HRSessionIdentity;
        return (si && typeof si.resolve === 'function') ? si.resolve() : '';
    }

    function _ensureChip() {
        if (_chip) return _chip;
        var root = document.getElementById('active-grants-root');
        if (!root) return null;
        _chip = document.createElement('button');
        _chip.type = 'button';
        _chip.id = 'active-grants-chip';
        _chip.className = 'agi-chip';
        _chip.setAttribute('aria-haspopup', 'dialog');
        _chip.setAttribute('aria-expanded', 'false');
        _chip.setAttribute('aria-label', 'Active access grants');
        _chip.title = 'Active access grants -- click to review or revoke';
        _chip.hidden = true;   // revealed once there is >= 1 grant
        var icon = document.createElement('i');
        icon.className = 'fa-solid fa-shield-halved';
        icon.setAttribute('aria-hidden', 'true');
        // Copy pass 2026-07-25: a VISIBLE name, not a bare shield. This chip and the
        // history button sit adjacent on the security surface, and the owner of the
        // IDE described both BY SHAPE ("the shield one") -- an icon is a mnemonic for
        // a name you already know, not the name itself. One word, mirroring the
        // composer row's own `.mode-label` grammar; the aria-label above stays as the
        // longer spoken name (it wins over inner text on a button, so the two are
        // separate contracts and neither pays for the other).
        var label = document.createElement('span');
        label.className = 'agi-label';
        label.textContent = 'Grants';
        var count = document.createElement('span');
        count.className = 'agi-count';
        count.textContent = '0';
        _chip.appendChild(icon);
        _chip.appendChild(label);
        _chip.appendChild(count);
        _chip.addEventListener('click', _toggle);
        root.appendChild(_chip);
        return _chip;
    }

    function _ensurePanel() {
        if (_panel) return _panel;
        _panel = document.createElement('div');
        _panel.id = 'active-grants-panel';
        _panel.className = 'agi-panel';
        _panel.setAttribute('role', 'dialog');
        _panel.setAttribute('aria-label', 'Active access grants');
        _panel.hidden = true;
        document.body.appendChild(_panel);
        return _panel;
    }

    function _updateChip() {
        var chip = _ensureChip();
        if (!chip) return;
        var n = _grants.length;
        var countEl = chip.querySelector('.agi-count');
        if (countEl) countEl.textContent = String(n);
        chip.hidden = n === 0;   // no grants -> nothing to indicate or revoke
        if (n === 0 && _open) _close();
    }

    function _renderPanel() {
        var panel = _ensurePanel();
        panel.innerHTML = '';   // clear (no data in this string -- structure below is createElement)
        var head = document.createElement('div');
        head.className = 'agi-head';
        head.textContent = 'Active access grants';
        panel.appendChild(head);

        if (!_grants.length) {
            var empty = document.createElement('div');
            empty.className = 'agi-empty';
            empty.textContent = 'No active grants.';
            panel.appendChild(empty);
            return;
        }

        _grants.forEach(function (g) {
            var row = document.createElement('div');
            row.className = 'agi-row';

            var meta = document.createElement('div');
            meta.className = 'agi-meta';

            var kind = document.createElement('span');
            kind.className = 'agi-kind agi-kind-' + (g.kind === 'egress' ? 'egress' : 'reach');
            kind.textContent = g.kind === 'egress' ? 'HOST' : 'PATH';

            var target = document.createElement('span');
            target.className = 'agi-target';
            target.textContent = g.target || '';   // untrusted (model-influenced) -> textContent

            var scope = document.createElement('span');
            scope.className = 'agi-scope';
            scope.textContent = g.scope || '';

            // Provenance label (T1-e1-R2): WHY this grant exists. A controlled
            // server enum ("user_pointed" | "scope_button"), not a model-influenced
            // string, but rendered via textContent like every other row value.
            var origin = document.createElement('span');
            if (g.origin === 'user_pointed') {
                origin.className = 'agi-origin agi-origin-pointed';
                origin.textContent = 'you named this';
                origin.title = 'Granted because you named this path in your message.';
            } else {
                origin.className = 'agi-origin agi-origin-button';
                origin.textContent = 'you allowed';
                origin.title = 'Granted because you clicked a remember-scope button on an approval card.';
            }

            meta.appendChild(kind);
            meta.appendChild(target);
            meta.appendChild(scope);
            meta.appendChild(origin);

            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'agi-revoke';
            btn.textContent = 'Revoke';
            btn.setAttribute('aria-label', 'Revoke ' + (g.scope || '') + ' access to ' + (g.target || ''));
            btn.addEventListener('click', function () { _revoke(g); });

            row.appendChild(meta);
            row.appendChild(btn);
            panel.appendChild(row);
        });
    }

    // Positioning lives in the SHARED anchor (js/components/viewport-anchor.js),
    // which the sibling history panel also consumes. This panel used to place
    // itself at a BARE `left: rect.left` with no clamp of any kind -- so with the
    // bypass danger badge live (the mode the defect was reported from) the chip
    // is pushed to x=1268 and this 320px panel spans to 1588.3 in a 1536
    // viewport: 52.3px off-screen, and the column that goes over the edge is the
    // Revoke buttons -- the only actionable thing on the surface. Measured, not
    // inferred. The shared module also re-runs the placement while the panel is
    // OPEN, which is the other half of the same defect class.
    //
    // Guarded like _sessionId() above: a load-order regression degrades to an
    // unpositioned panel rather than throwing on every open.
    function _anchor() {
        var a = window.HRViewportAnchor;
        return (a && typeof a.attach === 'function') ? a : null;
    }

    // The live detach for the open panel's resize tracking, or null when closed.
    var _untrack = null;

    function _open_() {
        var panel = _ensurePanel();
        _renderPanel();
        // UNHIDE BEFORE POSITIONING. `hidden` collapses the element, so a panel
        // measured while still hidden is 0 wide -- and a 0-width panel makes the
        // right-edge clamp a no-op, which is exactly the defect being fixed. The
        // pre-slice order here was the other way round (position, then unhide),
        // which is why simply borrowing the sibling's clamp would not have been
        // enough on its own. Both statements sit in the same synchronous block,
        // so no frame paints at the unclamped offset.
        panel.hidden = false;
        var chip = _ensureChip();
        if (_anchor() && chip) _untrack = _anchor().attach(chip, panel);
        _open = true;
        if (_chip) _chip.setAttribute('aria-expanded', 'true');
        document.addEventListener('mousedown', _onDocMouseDown, true);
        document.addEventListener('keydown', _onKeydown, true);
        // Fresh fetch on open (views over canonical state -- ADR-026).
        refresh();
    }

    function _close() {
        if (_panel) _panel.hidden = true;
        _open = false;
        if (_chip) _chip.setAttribute('aria-expanded', 'false');
        // The window subscription comes off with the document ones: nothing may
        // idle while the panel is shut.
        if (_untrack) { _untrack(); _untrack = null; }
        document.removeEventListener('mousedown', _onDocMouseDown, true);
        document.removeEventListener('keydown', _onKeydown, true);
    }

    function _toggle() { if (_open) _close(); else _open_(); }

    function _onDocMouseDown(e) {
        if (!_open) return;
        if (_panel && _panel.contains(e.target)) return;
        if (_chip && _chip.contains(e.target)) return;   // chip toggles itself
        _close();
    }

    function _onKeydown(e) {
        if (_open && e.key === 'Escape') { e.preventDefault(); _close(); }
    }

    function _revoke(g) {
        fetch(REVOKE_ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                session_id: _sessionId(),
                kind: g.kind,
                scope: g.scope,
                target: g.target,
            }),
        }).then(async function (res) {
            // permsafe-B R2: a revoke that did not land says why (a refused save
            // names the file a running command changed); the list still re-reads.
            var said = await window.hrSaveRefusal(res, REVOKE_NOT_SAVED);
            if (said && typeof window.showToast === 'function') window.showToast(said, 'error');
            refresh();   // re-fetch canonical state, never mutate the local list directly
        }).catch(function (err) {
            console.error('[ActiveGrants] revoke error:', err);
        });
    }

    // Public: re-fetch the live grant list and repaint. Called on mount, on open,
    // after revoke, and by the approval card after a scope-button grant.
    function refresh() {
        var sid = _sessionId();
        var url = GRANTS_ENDPOINT + '?session_id=' + encodeURIComponent(sid);
        fetch(url, { method: 'GET' }).then(function (res) {
            return res.ok ? res.json() : { grants: [] };
        }).then(function (data) {
            _grants = (data && Array.isArray(data.grants)) ? data.grants : [];
            _updateChip();
            if (_open) _renderPanel();
        }).catch(function (err) {
            console.error('[ActiveGrants] fetch error:', err);
        });
    }

    function _init() {
        _ensureChip();
        refresh();   // reveal project grants at load if any persist

        // 4a -- THE FALSE ZERO AFTER A RELOAD, and why one pull is not enough.
        //
        // The line above is the chip's only unprompted question, and it is asked
        // at DOMContentLoaded -- which is BEFORE the app knows which chat it is
        // in. `window.currentChat` is still bootstrap.js's 'default.json' at that
        // instant; the real chat arrives later, asynchronously, when
        // loadChatList() has awaited /api/chats and its deferred restore calls
        // switchChat. So the shared resolver cannot PROVE its chat-stamped
        // identity yet and correctly answers '' -- and the route, keying session
        // grants by id, correctly returns none. Measured on a live reload: the
        // one mount fetch goes out as `grants?session_id=` while resolve()
        // returns the real id moments later.
        //
        // Nothing re-asked. The chip's other refresh triggers are open() (behind
        // a chip that hid itself), revoke() (same), and the approval card after a
        // NEW grant -- so a live session grant read as zero on a security surface
        // until the user happened to grant something else. A false zero here is
        // strictly worse than an error: it is a confident, wrong reassurance.
        //
        // The fix is to PULL when the identity becomes resolvable rather than
        // wait for a push. chat-list.js routes EVERY currentChat mutation through
        // one setter (its own comment names that choke point as the fix for a bug
        // that shipped twice from patching seams one by one), so that setter now
        // announces the change and this chip re-asks. It also repairs the same
        // staleness across a chat SWITCH, which is the identical defect with a
        // different trigger.
        try {
            document.addEventListener('hyperrelay:chat-changed', function () { refresh(); });
        } catch (_) { /* non-DOM env -- the mount pull above still stands */ }
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _init);
    else _init();

    window.ActiveGrantsIndicator = { refresh: refresh, open: _open_, close: _close };
})();
