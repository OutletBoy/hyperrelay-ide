"""C2 Slice G-R2 source-introspection tripwires for the mid-pause mode push.

No JS test runner exists; these lock the load-bearing JS contract in
`js/services/interaction-mode.js` at the source level.

Root cause (G-R2 T1): the Rebuild transport emits NO `session_start` event
(rebuild_stream_client.js `_routeEvent` has no such case; the backend
`server/engine_rebuild` emits none), so `sessionStartHandler` -- the SOLE setter
of `window.activeAgenticSessionId` on the chat path -- never fires. The handle is
null for the ENTIRE rebuild turn, so the old bare `if (window.activeAgenticSessionId)`
guard around the `/set-mode` push silently dropped EVERY mid-pause mode change.
The fix recovers a provably-live session id from the pending approval card's
`data-session-id` (server-issued, present by construction while an approval is
outstanding) so the push reaches the broker for the NEXT tool decision.

Tripwire A (NO-SILENT-DROP): the push must NOT be gated behind a bare
`if (window.activeAgenticSessionId)` with no fallback, AND a pending-card session
recovery must exist. FAILS against pre-fix source.

Tripwire B (CONSENT-FORWARDING, Rider 3b): the setMode call must still forward
`options.consent` -- the F3 bypass typed-consent word must keep flowing through
this single funnel. PASSES pre-fix and post-fix (anti-regression on the fix).
"""
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_MODE_JS = _ROOT / "js" / "services" / "interaction-mode.js"


def _src():
    return _MODE_JS.read_text(encoding="utf-8")


def _norm(s):
    # Collapse runs of whitespace so structural regexes ignore indentation/newlines.
    return re.sub(r"\s+", " ", s)


def test_mode_js_exists():
    assert _MODE_JS.is_file(), "interaction-mode.js must exist"


def test_commit_funnel_still_pushes_setmode():
    # Sanity: the single funnel must still push a live mode change to the broker.
    assert "rebuildStreamClient.setMode(" in _src(), \
        "commitInteractionMode must still push the live mode via setMode"


# -- Tripwire A: NO-SILENT-DROP (FAILS pre-fix) ----------------------------

def test_no_bare_session_guard_around_setmode():
    # The pre-fix defect: the setMode push sat inside a bare
    #   if (window.activeAgenticSessionId) { rebuildStreamClient.setMode(window.activeAgenticSessionId, ...
    # which no-ops on the Rebuild path (the handle is never set). Forbid that
    # exact structure: a setMode gated directly on window.activeAgenticSessionId
    # with that same global passed straight in as the session argument.
    bad = re.compile(
        r"if\s*\(\s*window\.activeAgenticSessionId\s*\)\s*\{\s*"
        r"rebuildStreamClient\.setMode\s*\(\s*window\.activeAgenticSessionId\b"
    )
    assert not bad.search(_norm(_src())), (
        "setMode must NOT be gated behind a bare "
        "`if (window.activeAgenticSessionId)` passing that global straight in "
        "-- it silently drops every mid-pause change on the Rebuild path"
    )


def test_pending_card_session_fallback_exists():
    # The fix recovers the live session id from the pending approval card when
    # window.activeAgenticSessionId is absent. The card pins its server session id
    # on `.rac-card[data-session-id]` (rebuild-approval-card.js) -- the funnel must
    # read that recovery source so a mid-pause change still reaches the broker.
    s = _src()
    assert "rac-card" in s, (
        "the mode-push funnel must recover the pending approval card's session id "
        "(query the .rac-card element) when window.activeAgenticSessionId is null"
    )
    assert "data-session-id" in s, (
        "the fallback must read the pending card's data-session-id (its server "
        "session id) -- the provably-live source during an approval pause"
    )


# -- Tripwire B: CONSENT-FORWARDING (Rider 3b; PASSES pre- and post-fix) ----

def test_setmode_call_forwards_consent():
    # The F3 bypass consent word rides this funnel: a live switch to BYPASS must
    # carry options.consent to the /set-mode route. The fix must not regress it --
    # the setMode call must still forward options.consent as its consent argument.
    forwards = re.compile(r"rebuildStreamClient\.setMode\s*\([^;]*options\.consent")
    assert forwards.search(_norm(_src())), (
        "the setMode call must still forward options.consent (F3 bypass entry word)"
    )
