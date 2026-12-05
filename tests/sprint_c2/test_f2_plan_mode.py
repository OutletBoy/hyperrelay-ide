"""C2 Slice F2 -- PLAN mode security tripwires.
Oracle: docs/superpowers/specs/2026-06-27-c2-mode-system-design.md sec.4/5.
Design: A path-filter, realpath-contained plan-dir ALLOW, single-source, no silent escape.
"""
import pytest
from server.engine_rebuild import mode_policy
from server.engine_rebuild.mode_policy import Tier


def test_plan_axis1_exposes_edit_not_execute():
    tiers = mode_policy.availability_tiers("plan")
    assert Tier.EDIT in tiers, "PLAN must expose EDIT at AXIS-1 so file_write reaches the engine."
    assert Tier.EXECUTE not in tiers, "PLAN must NOT expose EXECUTE (no commands in plan mode)."
    assert Tier.READ in tiers and Tier.NET_READ in tiers, "PLAN keeps reads + web."


def test_plan_file_write_is_available_execute_is_not():
    assert mode_policy.is_tool_available("file_write", "plan") is True
    assert mode_policy.is_tool_available("bash", "plan") is False
    assert mode_policy.is_tool_available("repl", "plan") is False


def test_plan_offers_web_fetch_not_remote_trigger():
    # webfinish H4: the tier split, both ways.
    assert mode_policy.is_tool_available("web_fetch", "plan") is True
    assert mode_policy.is_tool_available("remote_trigger", "plan") is False


from pathlib import Path
from server.engine_rebuild import mode_state, plan_mode_state
# NOTE: SessionPermConfig lives in permission_engine (plan draft cited a non-existent
# state_schema module; corrected to the verified source -- see test_axis2_approval.py).
from server.engine_rebuild.permission_engine import (
    PermissionEngine, PermissionTier, SessionPermConfig,
)


@pytest.fixture
def plan_engine(tmp_path):
    mode_state._reset_for_tests()
    plan_mode_state._reset_for_tests()
    cfg = SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False)
    eng = PermissionEngine(cfg)
    mode_state.set_mode("s1", "plan")          # user picked PLAN
    yield eng, tmp_path
    mode_state._reset_for_tests()


def test_plan_write_under_plans_dir_is_auto(plan_engine):
    eng, root = plan_engine
    target = str(root / "plans" / "PLAN.md")
    d = eng.check_permission("file_write", {"path": target}, session_id="s1")
    assert d.tier is PermissionTier.SAFE_AUTO, f"plan-dir write must auto; got {d.tier} ({d.reason})"


def test_plan_write_outside_plans_dir_is_blocked(plan_engine):
    eng, root = plan_engine
    target = str(root / "src" / "app.py")           # in-workspace but NOT under plans/
    d = eng.check_permission("file_write", {"path": target}, session_id="s1")
    assert d.tier is PermissionTier.BLOCK, "non-plan-dir write in PLAN must BLOCK (write-anywhere guard)."


def test_plan_write_symlink_escape_is_blocked(plan_engine):
    eng, root = plan_engine
    (root / "plans").mkdir()
    outside = root.parent / "escape.txt"
    link = root / "plans" / "evil"                  # symlink under plans/ pointing OUT
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this host")
    d = eng.check_permission("file_write", {"path": str(link)}, session_id="s1")
    assert d.tier is PermissionTier.BLOCK, "a symlink escaping plans/ must BLOCK (realpath containment)."


def test_plan_write_traversal_escape_is_blocked(plan_engine):
    eng, root = plan_engine
    target = str(root / "plans" / ".." / "secret.txt")   # ../ escape
    d = eng.check_permission("file_write", {"path": target}, session_id="s1")
    assert d.tier is PermissionTier.BLOCK, "a ../ traversal out of plans/ must BLOCK."


def test_plan_delete_under_plans_dir_cards(plan_engine):
    # Helper advisory A: write/edit under plans/ auto, but DELETE cards (no silent loss of a prior plan).
    eng, root = plan_engine
    (root / "plans").mkdir()
    (root / "plans" / "old.md").write_text("x", encoding="utf-8")
    d = eng.check_permission("file_delete", {"path": str(root / "plans" / "old.md")}, session_id="s1")
    assert d.tier is PermissionTier.ASK_USER, "a delete under plans/ must CARD, not auto-run (data-safety)."
    # The card must be promotion-proof: apply_yolo must NOT lift it to SAFE_AUTO even under a
    # force-stamp / auto-approve session (a user in auto-approve who selects PLAN). never_auto is
    # the established mechanism (config self-protection precedent, permission_engine.py never_auto).
    promoted = eng.apply_yolo(d, session_id="s1")
    assert promoted.tier is PermissionTier.ASK_USER, "delete-under-plans card must survive apply_yolo."


def test_plan_reads_still_auto(plan_engine):
    eng, root = plan_engine
    d = eng.check_permission("file_read", {"path": str(root / "src" / "app.py")}, session_id="s1")
    assert d.tier is PermissionTier.SAFE_AUTO, "reads anywhere in-workspace stay auto in PLAN."


def test_non_plan_mode_unaffected(plan_engine):
    eng, root = plan_engine
    mode_state.set_mode("s1", "code")               # leave PLAN
    d = eng.check_permission("file_write", {"path": str(root / "src" / "app.py")}, session_id="s1")
    assert d.tier is not PermissionTier.BLOCK, "outside PLAN, the plan-block must not fire."


from server.engine_rebuild.tools.enter_plan_mode import EnterPlanModeTool
from server.engine_rebuild.tools.exit_plan_mode import ExitPlanModeTool
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.stream_events import ToolResultBlock


def _ctx(session_id="s1"):
    # ToolContext required fields (verified at source, tool_base.py:98-100): session_id, agent_id,
    # working_dir (the rest default). Supply all three.
    return ToolContext(session_id=session_id, agent_id="a1", working_dir=".")


def test_is_active_reads_through_mode_state():
    mode_state._reset_for_tests(); plan_mode_state._reset_for_tests()
    assert plan_mode_state.is_active("s1") is False
    mode_state.set_mode("s1", "plan")
    assert plan_mode_state.is_active("s1") is True, "is_active MUST read mode_state (single source)."
    mode_state.set_mode("s1", "code")
    assert plan_mode_state.is_active("s1") is False
    mode_state._reset_for_tests()


def test_enter_plan_mode_sets_mode_state():
    mode_state._reset_for_tests(); plan_mode_state._reset_for_tests()
    EnterPlanModeTool().execute({"reason": "drafting"}, _ctx())
    assert mode_state.get_mode("s1") == "plan", "enter_plan_mode MUST set the single source to plan."
    mode_state._reset_for_tests()


def test_enter_plan_mode_description_states_carve_out_not_blanket_refusal():
    # F2 tripwire: description() is MODEL-FACING -- the assembler injects it into the
    # system prompt (stream_request_parser.py:364 "description": tool.description();
    # tool_base.py:177-181). Post-F2 PLAN is NOT a blanket write-refusal -- writes under
    # plans/ auto-run. Guard the advertised capability so it can't silently regress to
    # the stale "refused while plan mode is active" blanket claim, which would make the
    # model believe it cannot use the plans/ carve-out at all.
    desc = EnterPlanModeTool().description()
    assert "plans/" in desc, "description() must advertise the plans/ write carve-out."
    assert "refused while plan mode is active" not in desc, \
        "stale pre-F2 blanket-refusal phrasing must not return."


def test_exit_plan_mode_refuses_silent_escape():
    # toolsfirst S5: running exit_plan_mode never leaves PLAN by itself -- it asks for the
    # plan card, and only the person's Approve on it ends plan mode (tests/test_planexit.py).
    from server.engine_rebuild import plan_exit
    mode_state._reset_for_tests(); plan_mode_state._reset_for_tests()
    mode_state.set_mode("s1", "plan")               # user-pinned PLAN
    res = ExitPlanModeTool().execute({"plan": "1. read"}, _ctx())
    assert mode_state.get_mode("s1") == "plan", "exit_plan_mode MUST NOT silently leave PLAN."
    assert plan_exit.is_plan_card(
        "exit_plan_mode", ToolResultBlock("t", res.content, False)), \
        "in PLAN, exit_plan_mode asks for the person's plan card."
    mode_state._reset_for_tests()


def test_exit_plan_mode_noop_when_not_plan():
    mode_state._reset_for_tests()
    mode_state.set_mode("s1", "code")
    res = ExitPlanModeTool().execute({"plan": "1. read"}, _ctx())
    assert "plan mode is not on" in res.content.lower()
    assert mode_state.get_mode("s1") == "code"
    mode_state._reset_for_tests()


def test_exit_plan_mode_description_states_refusal_not_blanket_exit():
    # F2 tripwire (symmetric twin of the enter_plan_mode description guard): exit's
    # description() is MODEL-FACING. Calling it in PLAN does NOT leave plan mode -- the
    # person approves the plan on a card (toolsfirst S5). Guard the advertised capability
    # so it can't regress to the stale "Leave plan mode and restore standard tool
    # permissions" blanket claim, which would tell the model a false capability contract.
    desc = ExitPlanModeTool().description()
    assert "approves" in desc and "card" in desc, "description() must state the person approves."
    assert "restore standard tool permissions" not in desc, \
        "stale pre-F2 blanket-exit phrasing must not return."


from pathlib import Path as _P
_REPO = _P(__file__).resolve().parents[2]


def test_catalogue_has_plan_row_after_chat():
    js = (_REPO / "js" / "services" / "mode-catalogue.js").read_text(encoding="utf-8")
    i_chat = js.find("id: 'chat'"); i_plan = js.find("'plan'"); i_code = js.find("'code'")
    assert -1 < i_chat < i_plan < i_code, "plan row MUST sit between chat and code (matrix order)."


def test_interaction_mode_accepts_plan():
    js = (_REPO / "js" / "services" / "interaction-mode.js").read_text(encoding="utf-8")
    import re
    arr = re.search(r"_isValidInteractionMode\(mode\)\s*\{.*?return\s*(\[.*?\])", js, re.S).group(1)
    assert "'plan'" in arr, "_isValidInteractionMode MUST accept 'plan'."
    pos = js.find("function _applyGearVisibility")
    assert "'plan'" in js[pos: pos + 400], "PLAN has no config panel -> gear hidden."
