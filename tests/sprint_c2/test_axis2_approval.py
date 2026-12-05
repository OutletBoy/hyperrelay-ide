"""Slice B -- AXIS-2 mode-aware approval. Drives mode_state directly (yolo_mode=False) because
the frontend force-stamp (yolo_mode=True -> effective bypass) is not removed until Slice D."""
import tempfile
import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine, SessionPermConfig, PermissionDecision, PermissionTier,
)
from server.engine_rebuild.tools.repl_tool import ReplTool


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def _engine(mode):
    """A non-force-yolo engine whose session mode is `mode` (driven via the broker)."""
    eng = PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False))
    mode_state.set_mode("s", mode)
    return eng


class _FakeTool:
    def __init__(self, name, requires_approval=False):
        self.name = name
        self.requires_approval = requires_approval

    def is_read_only(self, params):
        # Mirrors BaseTool's default (and the real ConfigTool in write mode). Lets a benign
        # config write fall through to the capability dispatch instead of AttributeError-ing,
        # matching the production path (the real ConfigTool implements is_read_only).
        return False


def test_block_is_never_promoted_in_any_mode():
    for mode in ("code", "bypass", "auto", "strict_chat"):
        eng = _engine(mode)
        d = PermissionDecision(tier=PermissionTier.BLOCK, reason="floor")
        out = eng.apply_yolo(d, tool=_FakeTool("bash"), session_id="s")
        assert out.tier is PermissionTier.BLOCK


def test_safe_auto_is_left_alone():
    eng = _engine("code")
    d = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="allowlisted")
    out = eng.apply_yolo(d, tool=_FakeTool("file_write"), session_id="s")
    assert out.tier is PermissionTier.SAFE_AUTO


def test_code_does_not_promote_edit_ask_user():
    eng = _engine("code")
    d = PermissionDecision(tier=PermissionTier.ASK_USER, reason="write")
    out = eng.apply_yolo(d, tool=_FakeTool("file_write"), session_id="s")
    assert out.tier is PermissionTier.ASK_USER          # CODE cards EDIT


def test_semi_auto_promotes_edit_but_not_execute():
    eng = _engine("semi_auto")
    edit = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "w"),
                          tool=_FakeTool("file_write"), session_id="s")
    assert edit.tier is PermissionTier.SAFE_AUTO        # SEMI-AUTO auto-edits
    ex = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                        tool=_FakeTool("bash"), session_id="s")
    assert ex.tier is PermissionTier.ASK_USER           # ...but cards EXECUTE


def test_bypass_promotes_execute():
    eng = _engine("bypass")
    out = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                         tool=_FakeTool("bash"), session_id="s")
    assert out.tier is PermissionTier.SAFE_AUTO


def test_auto_promotes_edit_execute_and_egress():
    # ADR-053 (LA 2026-07-04): AUTO auto-runs the gated tiers ahead of A3 (evolved from the C2
    # safe-degrade-to-card interim). The floors + carve-outs stay with the engine (tests below).
    eng = _engine("auto")
    for tname in ("file_write", "bash", "web_fetch"):
        out = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                             tool=_FakeTool(tname), session_id="s")
        assert out.tier is PermissionTier.SAFE_AUTO, tname


def test_repl_veto_still_cards_in_auto():
    # repl's mode-aware veto is bypass-ONLY (spec sec.6): ADR-053 unlocks AUTO's tiers, but repl
    # payloads are uninspectable -> the card holds in AUTO; BYPASS remains the repl escape hatch.
    eng = _engine("auto")
    out = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                         tool=ReplTool(), session_id="s")
    assert out.tier is PermissionTier.ASK_USER


def test_config_security_write_blocks_in_auto():
    # T1-e1s T2 / ADR-058 clarification 4 (FLIPPED from
    # test_config_security_write_never_auto_in_auto, which asserted never_auto CARD):
    # a model-driven config-tool write to a safety-toggle key is now a hard BLOCK, not
    # a card -- the Settings UI is the only write path. Load-bearing under ADR-053.
    eng = _engine("auto")
    d = eng.check_permission(
        "config", {"action": "write", "field_path": "feature_flags.agentic_auto_approve",
                   "value": True},
        session_id="s", tool=_FakeTool("config"),
    )
    assert d.tier is PermissionTier.BLOCK
    assert eng.apply_yolo(d, tool=_FakeTool("config"), session_id="s").tier is PermissionTier.BLOCK


def test_shell_catastrophic_blocks_in_auto():
    # The sec.3.4 floor is mode-independent: BLOCK survives AUTO promotion exactly as in bypass.
    eng = _engine("auto")
    d = eng.check_permission("bash", {"command": "rm -rf /"}, session_id="s", tool=_FakeTool("bash"))
    assert d.tier is PermissionTier.BLOCK
    assert eng.apply_yolo(d, tool=_FakeTool("bash"), session_id="s").tier is PermissionTier.BLOCK


def test_unclassified_tool_defers_to_engine():
    # A tool mode_policy neither tiers NOR lists as benign -> outside bypass apply_yolo
    # abstains (the engine's ASK stands). truebypass (561e3a8ee): bypass never asks, so
    # in bypass the same unclassified ask RUNS -- tests/test_truebypass.py::
    # test_bypass_promotes_every_ask (its tier-None tool case).
    code_out = _engine("code").apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "?"),
                                          tool=_FakeTool("some_unclassified_tool"), session_id="s")
    assert code_out.tier is PermissionTier.ASK_USER
    out = _engine("bypass").apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "?"),
                                       tool=_FakeTool("some_unclassified_tool"), session_id="s")
    assert out.tier is PermissionTier.SAFE_AUTO


def test_benign_control_and_relays_auto_promote_in_every_mode():
    # UNGATED_CONTROL_TOOLS + RELAY_TOOL_NAMES are standing-rule AUTO in EVERY mode (not
    # consequential agency) -- they must NOT card. Post-D fix: the engine conservatively gives
    # ASK_USER to these tier=None tools (is_read_only=False, no path); apply_yolo promotes them.
    for mode in ("strict_chat", "code", "bypass"):
        eng = _engine(mode)
        for tname in ("todo_write", "ask_user_question", "send_message", "agent"):
            out = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "?"),
                                 tool=_FakeTool(tname), session_id="s")
            assert out.tier is PermissionTier.SAFE_AUTO, (mode, tname)


def test_never_auto_flag_holds_even_in_bypass():
    eng = _engine("bypass")
    d = PermissionDecision(tier=PermissionTier.ASK_USER, reason="config danger", never_auto=True)
    out = eng.apply_yolo(d, tool=_FakeTool("config"), session_id="s")
    # The carve-out survives bypass -- never auto-run. truebypass (561e3a8ee): a
    # protected-config write in bypass is a plain wall refusal (BLOCK), not a card --
    # tests/test_truebypass.py::test_config_tool_security_write_is_wall_4.
    assert out.tier is PermissionTier.BLOCK
    assert "bypass mode still blocks this" in out.reason


def test_repl_veto_holds_outside_bypass_but_overrides_in_bypass():
    code_eng = _engine("code")
    carded = code_eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                                 tool=ReplTool(), session_id="s")
    assert carded.tier is PermissionTier.ASK_USER       # repl cards outside bypass

    bypass_eng = _engine("bypass")
    promoted = bypass_eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                                     tool=ReplTool(), session_id="s")
    assert promoted.tier is PermissionTier.SAFE_AUTO    # repl BYPASS-override (true yolo allows repl)


def test_yolo_mode_force_stamp_is_eliminated_live_mode_governs():
    # ADR-065 (2026-07-20): the legacy yolo_mode force-stamp short-circuit is ELIMINATED. A
    # yolo_mode=True config (the operator escape-hatch; the frontend stamp is long gone) no longer
    # blanket-promotes -- apply_yolo consults the LIVE mode for EVERY decision. So a tiered EXECUTE
    # tool CARDS in a restrictive live mode even with yolo_mode=True, and only a genuine auto-posture
    # mode (bypass here) promotes it. This is the ONE-SEAM proof: no cached/stamped value bypasses
    # live-mode enforcement. (yolo_mode survives ONLY as external_include_approved's non-mode gate.)
    eng = PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=True))

    mode_state.set_mode("s", "strict_chat")             # restrictive live mode
    carded = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                            tool=_FakeTool("bash"), session_id="s")
    assert carded.tier is PermissionTier.ASK_USER, "force-stamp gone: strict_chat does NOT promote bash"

    mode_state.set_mode("s", "bypass")                  # genuine auto-posture mode
    promoted = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                              tool=_FakeTool("bash"), session_id="s")
    assert promoted.tier is PermissionTier.SAFE_AUTO, "the LIVE mode (bypass) promotes -- not the stamp"

    # Benign control tools still auto-run in every mode (standing rule, not the stamp).
    ctrl = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                          tool=_FakeTool("todo_write"), session_id="s")
    assert ctrl.tier is PermissionTier.SAFE_AUTO


def test_repl_nuclear_payload_blocks_even_in_bypass():
    # The floor is NUCLEAR-ONLY (unambiguous, irreversible, system-level). It survives bypass.
    eng = _engine("bypass")
    for code in ("import shutil; shutil.rmtree('/')",
                 "import os; os.system('rm -rf /')",
                 "import os; os.system('mkfs.ext4 /dev/sda')"):
        d = eng.check_permission("repl", {"code": code}, session_id="s", tool=ReplTool())
        assert d.tier is PermissionTier.BLOCK, code
        # and BLOCK survives apply_yolo in bypass (floor invariant)
        assert eng.apply_yolo(d, tool=ReplTool(), session_id="s").tier is PermissionTier.BLOCK


def test_repl_routine_ops_not_blocked_in_bypass():
    # CALIBRATION (powershell_danger.py:100-104, LA-ratified): routine-destructive ops are NOT
    # floored -- they ride bypass auto-run (true yolo = mostly unconfined) or the card in other
    # modes. An over-broad floor that blocks routine ops in bypass trains users to disable it.
    # NOTE: os.remove('CLAUDE.md') is arg-dependent -> NOT caught by the speed-bump (the OS-FS slice
    # is its real boundary, sec.6); in non-bypass modes repl cards, so the human still sees it.
    eng = _engine("bypass")
    for code in ("import os; os.remove('scratch.txt')",
                 "import subprocess; subprocess.run(['ls', '-la'])",
                 "import shutil; shutil.rmtree('./build')",
                 "import os; os.system('rm -rf ./node_modules')",
                 "print(2 + 2)"):
        d = eng.check_permission("repl", {"code": code}, session_id="s", tool=ReplTool())
        assert d.tier is not PermissionTier.BLOCK, code


def test_config_security_write_blocks_even_in_bypass():
    # T1-e1s T2 / ADR-058 clarification 4 (FLIPPED from
    # test_config_security_write_never_auto_even_in_bypass, which asserted never_auto
    # CARD): a safety-toggle config write is a hard BLOCK in bypass too -- BLOCK is
    # mode-independent, so the model can never silently disable its own brakes.
    eng = _engine("bypass")
    for fp in ("feature_flags.agentic_auto_approve", "security.skill_scanning.scan_provider_id"):
        d = eng.check_permission(
            "config", {"action": "write", "field_path": fp, "value": "x"},
            session_id="s", tool=_FakeTool("config"),
        )
        assert d.tier is PermissionTier.BLOCK, fp
        assert eng.apply_yolo(d, tool=_FakeTool("config"), session_id="s").tier is PermissionTier.BLOCK


def test_config_benign_write_is_not_force_carded():
    eng = _engine("bypass")
    d = eng.check_permission(
        "config", {"action": "write", "field_path": "ui.theme", "value": "dark"},
        session_id="s", tool=_FakeTool("config"),
    )
    assert d.never_auto is False   # ordinary config writes are not self-protection-gated


def test_shell_catastrophic_blocks_in_bypass():
    eng = _engine("bypass")
    for cmd in ("rm -rf /", "mkfs.ext4 /dev/sda"):
        d = eng.check_permission("bash", {"command": cmd}, session_id="s", tool=_FakeTool("bash"))
        assert d.tier is PermissionTier.BLOCK
        assert eng.apply_yolo(d, tool=_FakeTool("bash"), session_id="s").tier is PermissionTier.BLOCK


def test_powershell_catastrophic_blocks_in_bypass():
    # Symmetry with the bash floor. Use a command tests/sprint12.8/test_powershell_danger.py already
    # asserts as BLOCK (e.g. a known Format-Volume / Clear-Disk / root Remove-Item -Recurse case) so
    # this rides the ratified PS grammar rather than guessing a pattern.
    eng = _engine("bypass")
    d = eng.check_permission("powershell", {"command": "Format-Volume -DriveLetter C"},
                             session_id="s", tool=_FakeTool("powershell"))
    assert d.tier is PermissionTier.BLOCK
    assert eng.apply_yolo(d, tool=_FakeTool("powershell"), session_id="s").tier is PermissionTier.BLOCK
