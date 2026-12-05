"""Static-check harness: every SSE event name the Rebuild engine emits must
have a corresponding ``case '<name>':`` in the frontend consumer.

This test guards against the SB-3.1 class of defect (a new SSE event lands
server-side but is silently dropped by the frontend switch's default branch).
It is intentionally implemented as text-level static parsing -- the project
has no JS test runner; Python static checks are the established convention
for cross-layer contract enforcement (per dispatch-schedule.md §5).

The harness covers two event-name sources:

1. ``_SSE_NAMES`` from ``server.engine_rebuild.sse_format`` -- the structured
   mapping from StreamEvent subclass to wire name.  New events added to this
   dict are automatically picked up.

2. A small hand-enumerated set of event names that are emitted via dedicated
   functions in the same module rather than through ``_SSE_NAMES``::

       format_sse_stream_end()  -> "stream_end"
       format_sse_turn_saved()  -> "turn_saved"

   These two are outside ``_SSE_NAMES`` by design (they carry no StreamEvent
   type) and must be explicitly listed here.  If a future sprint adds a third
   dedicated-function event, update this set alongside the backend addition.

Additionally this harness verifies the exhaustiveness lock-down (ADV-T3 Task 2):

3. The default branch must use ``console.error`` (not ``console.warn``) to
   surface unknown events as errors, not silent warnings.

4. In debug mode, the default branch must throw after logging so the host
   page's global error handler is activated.  Verified by the presence of a
   ``throw new Error(`` statement inside the default branch.

5. A module-level ``_DEBUG_MODE`` flag must exist as a single-edit toggle
   for enabling or suppressing the debug throw.

6. A per-session convention counter must track ``stream_end`` and
   ``turn_saved`` emission counts and warn on two specific violation
   patterns: more than one ``stream_end`` frame per session, and a
   ``turn_saved`` frame arriving after ``stream_end`` has already been seen.
"""
import pathlib

import pytest

# ---------------------------------------------------------------------------
# Collect all SSE event names the Rebuild engine can emit
# ---------------------------------------------------------------------------

from server.engine_rebuild.sse_format import _SSE_NAMES

# Event names emitted by dedicated formatting functions that live outside the
# _SSE_NAMES mapping.  These events bypass _SSE_NAMES for two structurally
# distinct reasons:
#
#   "stream_end"  -- emitted by format_sse_stream_end(), which carries no
#                    payload and corresponds to no StreamEvent subclass.
#   "turn_saved"  -- emitted by format_sse_turn_saved(payload: dict), which
#                    accepts a raw dict rather than a typed StreamEvent object;
#                    no TurnSaved StreamEvent subclass exists.
#
# See format_sse_stream_end() and format_sse_turn_saved() in
# server/engine_rebuild/sse_format.py.
_DEDICATED_FUNCTION_EVENTS: frozenset[str] = frozenset({
    "stream_end",
    "turn_saved",
})

# NOTE (C2 Slice E1 / A2b): `approval_request` and `approval_keepalive` were
# previously excluded here as backend-DORMANT (their frontend `case` branches
# were deferred to A2b). A2b activated them -- rebuild_stream_client.js now
# carries `case 'approval_request':` (fires onApprovalRequired -> the approval
# card) and a no-op `case 'approval_keepalive':`. The exclusion is therefore
# removed, so the coverage check below now requires both branches to exist.

# Full set of event names the backend may place on the wire.
# We exclude the "unknown" fallback string -- it is a defensive sentinel for
# unregistered types, not a real emission from any production code path.
ALL_EMITTED_EVENTS: frozenset[str] = (
    frozenset(_SSE_NAMES.values()) | _DEDICATED_FUNCTION_EVENTS
) - {"unknown"}

assert len(ALL_EMITTED_EVENTS) >= 10, (
    f"ALL_EMITTED_EVENTS resolved to only {len(ALL_EMITTED_EVENTS)} entries; "
    "_SSE_NAMES may be empty or the import path has drifted."
)


# ---------------------------------------------------------------------------
# Read the frontend consumer source once
# ---------------------------------------------------------------------------

_REPO_ROOT = pathlib.Path(__file__).parent.parent
_CLIENT_PATH = _REPO_ROOT / "js" / "services" / "rebuild_stream_client.js"

_CLIENT_SOURCE: str = _CLIENT_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Parametrised assertions -- one per event name
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("event_name", sorted(ALL_EMITTED_EVENTS))
def test_frontend_has_case_for_event(event_name: str) -> None:
    """Assert that the frontend switch contains a case branch for *event_name*.

    The check is a literal substring match on ``case '<event_name>':`` using
    the single-quote convention that the rest of the switch already follows.
    A test failure pinpoints the exact event name that lacks frontend coverage,
    making the defect immediately actionable without reading raw console output.
    """
    expected_case = f"case '{event_name}':"
    assert expected_case in _CLIENT_SOURCE, (
        f"Frontend consumer at {_CLIENT_PATH.relative_to(_REPO_ROOT)} has no "
        f"'{expected_case}' branch.  The Rebuild engine emits this SSE event "
        f"but the switch drops it to the default (console.warn) handler.  "
        f"Add a case branch to _routeEvent() to restore correct rendering."
    )


# ---------------------------------------------------------------------------
# Exhaustiveness lock-down assertions (ADV-T3 Task 2)
# ---------------------------------------------------------------------------

def test_default_branch_uses_console_error() -> None:
    """Unknown events must be logged at error severity, not quietly warned.

    Before the lock-down, the default branch emitted ``console.warn``, which
    a developer might miss during normal operation.  Post lock-down, unknown
    events must surface via ``console.error`` so they are visually distinct
    and captured by error-monitoring integrations.

    This test extracts the default block body using a regex that captures
    everything from ``default:`` through the next ``case `` boundary or
    the closing brace of the switch, anchored to the region after the last
    explicit case clause.  This avoids brittle fixed-window slicing whose
    buffer margin erodes whenever a substantive comment is added to the block.
    """
    import re

    last_case_pos = _CLIENT_SOURCE.rfind("case '")
    default_pos = _CLIENT_SOURCE.find("default:", last_case_pos)
    assert default_pos != -1, (
        "Could not locate 'default:' label after the last case clause in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)}.  "
        "The switch structure may have changed; update this test's locator."
    )
    # Extract the default block body: everything from 'default:' up to the
    # next 'case ' line (impossible here since default is last) or the first
    # closing brace that terminates the switch body.  re.DOTALL lets '.' span
    # newlines so the match works across the multi-line block.
    tail = _CLIENT_SOURCE[default_pos:]
    m = re.search(r"default:\s*(.*?)(?=\n\s*case |\n\s*\}\s*\n)", tail, re.DOTALL)
    assert m is not None, (
        "Block-extraction regex could not isolate the default branch body.  "
        "The switch may be structured differently than expected; review the regex "
        "pattern against the current _routeEvent() implementation."
    )
    default_block = m.group(0)

    assert "console.error(" in default_block, (
        f"The default branch in _routeEvent() does not contain 'console.error('.  "
        f"Unknown SSE events must be reported at error severity (not console.warn) "
        f"so they surface in error-monitoring integrations.  "
        f"Update the default branch to call console.error with the event type and data."
    )
    # The old silent-absorb console.warn must not remain for the unhandled-event path.
    assert "console.warn('[RebuildStreamClient] unhandled SSE event:" not in default_block, (
        f"The old silent-absorb console.warn call is still present in the default branch.  "
        f"Replace it with console.error so unknown events fail loudly."
    )


def test_default_branch_throws_in_debug_mode() -> None:
    """The default branch must throw an Error in debug mode.

    A ``console.error`` alone is insufficient: it can be filtered by the
    host page's console level.  A thrown Error ensures the host page's
    global error handler (window.onerror / unhandledrejection) is
    activated in debug mode, making the failure impossible to overlook.

    Verified by the presence of ``throw new Error(`` inside the default
    block body.  The window is sized at 1000 chars to accommodate the full
    default block body including the _DEBUG_MODE guard and throw statement.
    """
    last_case_pos = _CLIENT_SOURCE.rfind("case '")
    default_pos = _CLIENT_SOURCE.find("default:", last_case_pos)
    assert default_pos != -1, (
        "Could not locate 'default:' label; switch structure may have changed."
    )
    # 1000-char window covers the full default block body including
    # the console.error call, _DEBUG_MODE guard, and throw statement.
    default_block = _CLIENT_SOURCE[default_pos: default_pos + 1000]

    assert "throw new Error(" in default_block, (
        f"The default branch in _routeEvent() must include 'throw new Error(' "
        f"so unknown SSE events cause an observable failure in debug mode.  "
        f"Wrap the throw in a _DEBUG_MODE guard if production suppression is needed."
    )


def test_debug_mode_flag_exists() -> None:
    """A module-level _DEBUG_MODE flag must exist for single-edit production toggle.

    Without a named flag, flipping debug behavior requires hunting for every
    affected code site.  The flag is defined once at module scope and
    referenced by both the default-branch throw guard and the convention
    counter.
    """
    assert "_DEBUG_MODE" in _CLIENT_SOURCE, (
        f"Module-level '_DEBUG_MODE' constant not found in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)}.  "
        f"Add 'const _DEBUG_MODE = true;' near the top of the file so debug "
        f"and production behavior is controlled from a single declaration."
    )


# ---------------------------------------------------------------------------
# Convention-runtime counter assertions (ADV-T3 Task 2, Sprint 3L-mu spec)
# ---------------------------------------------------------------------------

def test_session_convention_counter_reset_on_new_session() -> None:
    """The per-session counter must be reset when a new SSE session starts.

    'Session start' corresponds to sendMessage() beginning a new request.
    This test verifies two structural requirements:

    1. The ``_streamEndSeen = false`` assignment appears at least twice in
       the JS source -- once in the constructor (field initialization) and
       once in ``sendMessage()`` (per-session reset before the fetch).

    2. At least one of those assignments lives inside the ``sendMessage``
       method body, confirming that the counter is genuinely cleared on
       each call and not merely declared once.

    Convention counter state that carries over between sessions would produce
    false violation warnings on the second request in a reused client instance.
    """
    import re

    # Requirement 1: the false-assignment must appear at least twice
    # (constructor init + sendMessage reset).
    assignments = re.findall(r"_streamEndSeen\s*=\s*false", _CLIENT_SOURCE)
    assert len(assignments) >= 2, (
        f"Expected '_streamEndSeen = false' to appear at least twice in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)} (constructor + sendMessage), "
        f"but found {len(assignments)} occurrence(s).  "
        f"Add an explicit reset inside sendMessage() so each call starts with "
        f"a clean per-session convention counter."
    )

    # Requirement 2: the sendMessage body must contain the reset.
    # Extract the sendMessage method body (everything between the opening
    # brace and the matching close, using a heuristic that works for the
    # current 4-space-indented class layout).
    send_match = re.search(
        r"async\s+sendMessage\s*\([^)]*\)\s*\{(.*?)\n    \}",
        _CLIENT_SOURCE,
        re.DOTALL,
    )
    assert send_match is not None, (
        "Could not extract sendMessage() body via regex.  "
        "The method signature or indentation may have changed; update this test's extractor."
    )
    send_body = send_match.group(1)
    assert re.search(r"_streamEndSeen\s*=\s*false", send_body), (
        f"No '_streamEndSeen = false' assignment found inside sendMessage() body in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)}.  "
        f"The reset must be placed inside sendMessage() (not only in the constructor) "
        f"so reused client instances start each request with a clean convention counter."
    )


def test_stream_end_duplicate_violation_check_exists() -> None:
    """The convention counter must warn when stream_end arrives more than once.

    A second stream_end frame within the same session violates the Sprint 3L-mu
    plan's convention and indicates an emitter bug.  The frontend must surface
    this as a structured console.warn with a prefix distinguishing it from
    normal operation warnings.

    Verified by checking the JS source for a string that references the
    multiple-stream_end violation condition.
    """
    # Accept any reasonable phrasing that captures the multiple-stream_end
    # concern.  The exact string is the implementer's choice; we search for
    # the key concept strings.
    has_violation_warn = (
        "multiple stream_end" in _CLIENT_SOURCE
        or "stream_end received more than once" in _CLIENT_SOURCE
        or "duplicate stream_end" in _CLIENT_SOURCE
    )
    assert has_violation_warn, (
        f"No stream_end duplicate-violation warning found in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)}.  "
        f"Add a convention check in the stream_end case branch that warns when "
        f"_streamEndSeen is already true: "
        f"'convention violation: multiple stream_end frames in single session'."
    )


def test_turn_saved_after_stream_end_violation_check_exists() -> None:
    """The convention counter must warn when turn_saved arrives after stream_end.

    Per the Sprint 3L-mu plan, turn_saved is expected before stream_end.
    A turn_saved that arrives after stream_end has already been observed is
    an ordering violation that suggests either an emitter bug or a race in
    the response-assembly path.

    Verified by checking the JS source for a string that references the
    after-stream_end ordering concern.
    """
    has_ordering_warn = (
        "after stream_end" in _CLIENT_SOURCE
        or "turn_saved arrived after" in _CLIENT_SOURCE
        or "turn_saved after stream_end" in _CLIENT_SOURCE
    )
    assert has_ordering_warn, (
        f"No turn_saved-after-stream_end ordering violation warning found in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)}.  "
        f"Add a convention check in the turn_saved case branch that warns when "
        f"_streamEndSeen is true: "
        f"'convention violation: turn_saved arrived after stream_end'."
    )
