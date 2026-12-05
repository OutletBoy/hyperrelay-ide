"""
SSE Emit/Consume Parity Test
==============================
Cross-language contract guard: the set of wire-event names the backend
registry declares MUST exactly equal the set of event names the frontend
_routeEvent switch handles.

This test guards against future drift where a new server-side event lands
but the frontend switch is not updated (or vice versa).  It uses pure
text-level static analysis on the JS source -- no JS runtime, no mocking.
The regex pattern is documented inline so future maintainers understand
its scope and limitations.

Both sources are treated as sets; order is irrelevant.  Any asymmetry
surfaces as an actionable test failure naming the missing event.
"""

from __future__ import annotations

import pathlib
import re

import pytest

# ---------------------------------------------------------------------------
# Consume-set: extract from the frontend switch via regex
# ---------------------------------------------------------------------------

_REPO_ROOT = pathlib.Path(__file__).parent.parent
_CLIENT_PATH = _REPO_ROOT / "js" / "services" / "rebuild_stream_client.js"

# Pattern rationale: matches literal ``case '<name>':`` inside the
# _routeEvent switch statement.  Single-quote convention is enforced by
# the existing switch body.  The capture group isolates the event name
# string.  This regex does NOT handle multi-case fall-through
# (``case 'a': case 'b': ...``) as a single entry; the frontend currently
# lists each name on its own line, so one-pattern-per-case is correct.
# If the frontend is reformatted to use fall-through, update this pattern.
_CASE_PATTERN = re.compile(r"case\s+'([^']+)':")


def _extract_frontend_event_names() -> frozenset[str]:
    """Parse the frontend _routeEvent switch for all handled event names."""
    source = _CLIENT_PATH.read_text(encoding="utf-8")
    return frozenset(_CASE_PATTERN.findall(source))


_FRONTEND_EVENTS: frozenset[str] = _extract_frontend_event_names()


# ---------------------------------------------------------------------------
# Emit-set: ask the backend registry
# ---------------------------------------------------------------------------

from server.engine_rebuild.sse_event_catalog import WireEventCatalog

def _extract_backend_event_names() -> frozenset[str]:
    """Query the typed registry for all registered wire-event names."""
    schema = WireEventCatalog.json_schema()
    return frozenset(e["name"] for e in schema["events"])


_BACKEND_EVENTS: frozenset[str] = _extract_backend_event_names()


# ---------------------------------------------------------------------------
# Sanity guards (fail fast if either source is unexpectedly empty)
# ---------------------------------------------------------------------------

def test_frontend_events_non_empty():
    """Frontend event extraction must find at least 13 handled event names."""
    assert len(_FRONTEND_EVENTS) >= 13, (
        f"Only {len(_FRONTEND_EVENTS)} frontend events found; regex may have drifted. "
        f"Check that {_CLIENT_PATH.relative_to(_REPO_ROOT)} still uses single-quoted "
        f"case labels matching the pattern {_CASE_PATTERN.pattern!r}."
    )


def test_backend_events_non_empty():
    """Backend registry must contain at least 13 registered events."""
    assert len(_BACKEND_EVENTS) >= 13, (
        f"Only {len(_BACKEND_EVENTS)} backend events registered; "
        f"WireEventCatalog.json_schema() may be returning an incomplete set."
    )


# ---------------------------------------------------------------------------
# Parity assertions
# ---------------------------------------------------------------------------

def test_backend_events_have_frontend_coverage():
    """Every backend-registered event name must appear as a handled case in the frontend.

    Failure means the backend can emit an event the frontend drops silently
    into the default console.warn branch.
    """
    uncovered = _BACKEND_EVENTS - _FRONTEND_EVENTS
    assert not uncovered, (
        f"Backend emits {len(uncovered)} event(s) with no frontend case branch: "
        f"{sorted(uncovered)}.  Add corresponding case clauses to _routeEvent() in "
        f"{_CLIENT_PATH.relative_to(_REPO_ROOT)} to prevent silent event loss."
    )


def test_frontend_cases_have_backend_registration():
    """Every frontend case must correspond to a registered backend event.

    Failure means the frontend handles an event the backend no longer emits,
    indicating a stale case clause or a missing backend registration.
    """
    orphans = _FRONTEND_EVENTS - _BACKEND_EVENTS
    assert not orphans, (
        f"Frontend handles {len(orphans)} event(s) not registered in the backend: "
        f"{sorted(orphans)}.  Either remove the stale case clause from _routeEvent() "
        f"or add the event to WireEventCatalog."
    )


def test_exact_parity():
    """Composite guard: emit-set and consume-set must be identical.

    This is the canonical cross-language contract assertion; the two tests
    above provide more actionable diagnostic output when only one direction
    is violated.
    """
    assert _BACKEND_EVENTS == _FRONTEND_EVENTS, (
        f"Parity mismatch.\n"
        f"Backend-only: {sorted(_BACKEND_EVENTS - _FRONTEND_EVENTS)}\n"
        f"Frontend-only: {sorted(_FRONTEND_EVENTS - _BACKEND_EVENTS)}"
    )
