"""Repl approval floor -- EVOLVED for C2 Slice B (ADR-029 sanctioned tripwire evolution).

ORIGINAL (Epic A hotfix, RIDER A, `8ecc20c`): repl declared `requires_approval=True` and
apply_yolo Gate G1 treated that as an *unconditional* absolute veto -- repl's ASK_USER was
never promoted to SAFE_AUTO, even under force-yolo ("repl always cards, even in Bypass").

EVOLVED (C2 Slice B, spec sec.6): the veto is now MODE-AWARE. repl cards in every mode EXCEPT
BYPASS; in BYPASS (true yolo) the override lets a benign repl auto-run, and the deny-set is the
sec.3.4 catastrophic floor + the repl catastrophic speed-bump + the one-time consent modal --
NOT the card. This is the matrix's `BYPASS x EXECUTE(repl) = auto` cell. The change is
ADR-029-sanctioned tripwire EVOLUTION (an LA-approved feature legitimately changed the guarded
property), NOT a regression: a red on the OLD "cards even in Bypass" assertion is the feature
landing, not a defect. Do NOT restore an unconditional veto.

REGRESSION TRIPWIRE (evolved): these now guard the NEW invariants --
  - repl still cards-by-default outside BYPASS (declaration intact + non-bypass cards),
  - BYPASS overrides the veto for a benign payload (the feature),
  - the sec.3.4 catastrophic floor still BLOCKs in BYPASS (the floor survives the override).
If a future change drops the BYPASS-override OR lets a catastrophic repl payload through in
bypass, these go red. The repl guardrail-self-protection residual (arg-dependent deletes a
naive scan cannot catch) is the deferred OS-FS slice (S14/ADR-049), not this band-aid.
"""
import tempfile

from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    SessionPermConfig,
    PermissionDecision,
    PermissionTier,
)
from server.engine_rebuild.tools.repl_tool import ReplTool

_SID = "repl-floor"


def _code_engine() -> PermissionEngine:
    """A non-force-yolo engine whose session mode is CODE (repl cards)."""
    e = PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False))
    mode_state.set_mode(_SID, "code")
    return e


def _bypass_engine() -> PermissionEngine:
    """A non-force-yolo engine whose session mode is BYPASS (repl override active)."""
    e = PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False))
    mode_state.set_mode(_SID, "bypass")
    return e


def setup_function(_):
    mode_state._reset_for_tests()


def teardown_function(_):
    mode_state._reset_for_tests()


def test_repl_declares_requires_approval():
    assert ReplTool().requires_approval is True   # cards-by-default declaration is unchanged


def test_repl_cards_outside_bypass():
    e = _code_engine()
    d = e.check_permission("repl", {"code": "print('hi')"}, session_id=_SID, tool=ReplTool())
    d = e.apply_yolo(d, tool=ReplTool(), session_id=_SID)
    assert d.tier is PermissionTier.ASK_USER       # repl cards in non-bypass modes


def test_repl_benign_promotes_in_bypass():
    e = _bypass_engine()
    d = e.check_permission("repl", {"code": "print('hi')"}, session_id=_SID, tool=ReplTool())
    d = e.apply_yolo(d, tool=ReplTool(), session_id=_SID)
    assert d.tier is PermissionTier.SAFE_AUTO       # BYPASS-override (true yolo allows repl)


def test_repl_catastrophic_blocks_even_in_bypass():
    e = _bypass_engine()
    d = e.check_permission("repl", {"code": "import shutil; shutil.rmtree('/')"},
                           session_id=_SID, tool=ReplTool())
    assert d.tier is PermissionTier.BLOCK           # speed-bump floor holds in bypass
