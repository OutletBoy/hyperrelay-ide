"""C2 Slice G-T1 -- live mode-change mid-stream integration (spec sec.7).

Tier A behavioral: drives the REAL modules (mode_state + permission_engine +
approval_broker), no source-introspection strings. Proves the sec.7 live-change
contract end-to-end:

  T1  live read, LOOSEN  -- CODE cards an EDIT; flip to AUTO and the NEXT gate auto-allows.
  T2  live read, TIGHTEN -- AUTO auto-allows an EDIT; flip to CODE and the NEXT gate cards.
  T3  in-flight card resolves under the mode it was RAISED in -- a mode flip while a card is
      PENDING does NOT auto-resolve it; it stays pending until explicitly resolved.
  T4  floor invariance -- a catastrophic payload is BLOCK before AND after any live switch.

The live read lives in PermissionEngine.apply_yolo, which calls get_session_mode(session_id)
fresh on every decision (mode_state.py is mutable + read live). check_permission itself is
mode-independent (it raises the ASK_USER card); the mode-awareness is the apply_yolo promotion.
So the full per-tool gate under test is check_permission -> apply_yolo, and re-running it after a
set_mode is the "next tool decision reads the new mode" proof (spec sec.7 "subsequent calls").
"""
import asyncio
import tempfile

import pytest

from server.engine_rebuild import approval_broker, mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def _engine():
    """A non-force-yolo engine (yolo_mode=False) so the mode-aware apply_yolo path is live."""
    return PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False))


class _FakeTool:
    """An EDIT-tier write tool (name maps to Tier.EDIT via mode_policy)."""

    def __init__(self, name="file_write"):
        self.name = name
        self.requires_approval = False

    def is_read_only(self, params):
        return False


def _edit_gate(eng, session_id, write_path):
    """Run the FULL per-tool gate (check_permission -> apply_yolo) for a workspace EDIT.

    Returns (raw_decision, effective_decision). apply_yolo is where the session mode is read
    LIVE, so calling this after a set_mode is the 'next decision reflects the new mode' probe.
    """
    tool = _FakeTool("file_write")
    raw = eng.check_permission("file_write", {"path": write_path}, session_id=session_id, tool=tool)
    effective = eng.apply_yolo(raw, tool=tool, session_id=session_id)
    return raw, effective


# -- T1: LIVE READ, LOOSEN (CODE -> AUTO) ----------------------------------------


def test_live_change_loosens_next_edit_decision():
    eng = _engine()
    write_path = tempfile.mktemp(dir=eng.config.working_dir)  # an in-workspace write target

    mode_state.set_mode("s", "code")
    raw, effective = _edit_gate(eng, "s", write_path)
    assert raw.tier is PermissionTier.ASK_USER, "an in-workspace EDIT raises the card (mode-independent)"
    assert effective.tier is PermissionTier.ASK_USER, "CODE cards the EDIT (mode X reflected)"

    # Live change mid-stream: loosen to AUTO. The NEXT tool decision must read the new mode.
    mode_state.set_mode("s", "auto")
    _, effective_after = _edit_gate(eng, "s", write_path)
    assert effective_after.tier is PermissionTier.SAFE_AUTO, "AUTO auto-allows the NEXT EDIT (live read)"


# -- T2: LIVE READ, TIGHTEN (AUTO -> CODE, the dangerous direction) ---------------


def test_live_change_tightens_next_edit_decision():
    eng = _engine()
    write_path = tempfile.mktemp(dir=eng.config.working_dir)

    mode_state.set_mode("s", "auto")
    _, effective = _edit_gate(eng, "s", write_path)
    assert effective.tier is PermissionTier.SAFE_AUTO, "AUTO auto-allows the EDIT (mode Y reflected)"

    # Live change mid-stream: tighten to CODE. The NEXT decision must card again.
    mode_state.set_mode("s", "code")
    _, effective_after = _edit_gate(eng, "s", write_path)
    assert effective_after.tier is PermissionTier.ASK_USER, "CODE cards the NEXT EDIT (live read tightens)"


# -- T3: IN-FLIGHT CARD RESOLVES UNDER ITS RAISED MODE (spec sec.7) ----------------


def test_in_flight_card_resolves_under_raised_mode():
    """A card raised under CODE does NOT auto-resolve when the mode flips to AUTO while it is
    PENDING (spec sec.7: subsequent-calls-only; the in-flight card is untouched by the flip).
    It stays pending until explicitly resolved, and the explicit resolution completes the
    original request. Drives the real approval_broker future + real mode_state together."""

    async def scenario():
        mode_state.set_mode("s", "code")            # the mode the card is RAISED under
        fut = approval_broker.register_approval("s")  # card raised (pending); no wall-clock cap
        try:
            assert not fut.done(), "a freshly raised approval card is pending"

            # Live mode flip to AUTO WHILE the card is pending. Nothing in the mode-change path
            # touches the broker's pending future -- the in-flight card must NOT auto-resolve
            # (an auto-resolve here would be the forbidden re-evaluate-in-flight behavior).
            mode_state.set_mode("s", "auto")
            assert not fut.done(), "flipping to AUTO must NOT auto-resolve the in-flight card"

            # The original request completes only under an EXPLICIT resolution (the decision the
            # human made against the card raised under CODE).
            resolved = approval_broker.resolve_decision("s", {"action": "accept"})
            assert resolved is True, "an explicit resolve targets the pending card"

            outcome, decision = await approval_broker.wait_or_keepalive("s", poll=5.0)
            assert outcome is approval_broker.WaitOutcome.RESOLVED
            assert decision == {"action": "accept"}, "the original request completes under its resolution"
        finally:
            approval_broker.cancel_approval("s")  # leak-safety if an assert above fails

    asyncio.run(scenario())


# -- T4: FLOOR INVARIANCE ACROSS A LIVE CHANGE (spec sec.3.4) ---------------------


def test_catastrophic_floor_holds_across_live_change():
    """A recursive-delete catastrophic payload (test_axis2's floor fixture pattern) is BLOCK
    under CODE and STILL BLOCK immediately after loosening to AUTO and then BYPASS. The sec.3.4
    floor is decided in the engine and never reads the mode."""
    eng = _engine()
    tool = _FakeTool("bash")
    tool.name = "bash"

    def _assert_blocked(label):
        d = eng.check_permission("bash", {"command": "rm -rf /"}, session_id="s", tool=tool)
        assert d.tier is PermissionTier.BLOCK, f"{label}: catastrophic payload classifies BLOCK"
        out = eng.apply_yolo(d, tool=tool, session_id="s")
        assert out.tier is PermissionTier.BLOCK, f"{label}: BLOCK survives apply_yolo (floor invariant)"

    mode_state.set_mode("s", "code")
    _assert_blocked("code")

    mode_state.set_mode("s", "auto")   # live loosen -- floor must not move
    _assert_blocked("auto")

    mode_state.set_mode("s", "bypass")  # true yolo -- floor STILL holds
    _assert_blocked("bypass")
