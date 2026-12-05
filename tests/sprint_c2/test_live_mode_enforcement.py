"""ADR-065 -- LIVE-EFFECTIVE MID-STREAM MODE ENFORCEMENT.

Tier A behavioral: drives the REAL dispatch pipeline (tool_dispatcher.dispatch_tool_use
+ permission_engine + mode_state), no source-introspection. Proves the contract that a
turn is NOT a mode snapshot -- every tool dispatch evaluates BOTH axes against the LIVE
mode read at dispatch time:

  AXIS-1 (availability): a tool whose tier the live mode does not expose is REFUSED with a
      graceful, NON-carding tool result (Talk modes have no approval surface), never executed.
  AXIS-2 (posture): the promotion/card decision reads the live mode for EVERY turn.

The mid-stream repro (auto -> Pure Chat, tools kept running) is closed by the AXIS-1 gate,
which runs BEFORE apply_yolo so the (now-eliminated) yolo force-stamp cannot bypass it.

T5 map (dispatch FIRE file 2026-07-21):
  (i)   auto->strict_chat downgrade  -> next tool REFUSED (not executed, not carded) + audit line
  (ii)  auto->code downgrade         -> next EXECUTE call CARDS (posture downgrade bites)
  (iii) code->auto upgrade           -> a previously-carding EDIT auto-runs (live-effective upgrade)
  (iv)  un-switched auto             -> byte-identical (EDIT auto-runs; read auto-runs)
  (v)   un-switched auto             -> the A3 band still consults exactly as before
"""
import asyncio
import json
from pathlib import Path

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


class _EditProbe(BaseTool):
    """An EDIT-tier write tool (name -> Tier.EDIT). Records whether execute() ran."""

    def __init__(self, name="file_write"):
        self._name = name
        self.executed = False

    @property
    def name(self):
        return self._name

    def description(self):
        return "live-mode-enforcement EDIT probe"

    def input_schema(self):
        return {"type": "object", "properties": {"path": {"type": "string"}}}

    def is_read_only(self, params):
        return False

    def is_destructive(self, params):
        return False

    def validate(self, params, ctx):
        return ValidationResult.ok()

    def execute(self, params, ctx):
        self.executed = True
        return ToolResult(content="edited", is_error=False)


class _BashProbe(BaseTool):
    """An EXECUTE-tier tool (name='bash' -> Tier.EXECUTE)."""

    def __init__(self):
        self.executed = False

    @property
    def name(self):
        return "bash"

    def description(self):
        return "live-mode-enforcement EXECUTE probe"

    def input_schema(self):
        return {"type": "object", "properties": {"command": {"type": "string"}}}

    def is_read_only(self, params):
        return False

    def validate(self, params, ctx):
        return ValidationResult.ok()

    def execute(self, params, ctx):
        self.executed = True
        return ToolResult(content="ran", is_error=False)


def _dispatch(tool, tu_input, session_id, tmp_path):
    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False))
    tu = ToolUseBlock(tool_use_id="tu1", name=tool.name, input=tu_input)
    ctx = ToolContext(session_id=session_id, agent_id="agentX", working_dir=str(tmp_path))
    return asyncio.run(dispatch_tool_use(tu, ctx, {tool.name: tool}, eng))


# -- (i) mid-turn auto->strict_chat downgrade: next tool REFUSED (not carded, not executed) ------

def test_downgrade_to_strict_chat_refuses_next_tool(tmp_path):
    mode_state.set_mode("s", "auto")            # turn started auto
    mode_state.set_mode("s", "strict_chat")     # live mid-stream downgrade to a Talk mode
    tool = _EditProbe()
    p = str(tmp_path / "f.txt")
    result, log = _dispatch(tool, {"path": p}, "s", tmp_path)

    assert result.is_error is True, "a mode-refused tool returns an error result"
    assert log.error_reason == "mode_unavailable", "AXIS-1 refusal, distinct from a card"
    assert log.error_reason != "permission_ask_user", "a Talk-mode refusal is NOT an approval card"
    assert tool.executed is False, "the refused tool must NOT execute"


def test_downgrade_refusal_writes_an_audit_line(tmp_path, monkeypatch):
    recorded = {}

    from server.engine_rebuild import tool_dispatcher as td

    def _capture(session_id, tool_name, decision, *, promoted, **_extra):
        recorded["tier"] = decision.tier.name
        recorded["tool"] = tool_name
        recorded["reason"] = decision.reason

    monkeypatch.setattr(td, "_audit_record", _capture)

    mode_state.set_mode("s", "strict_chat")
    tool = _EditProbe()
    _dispatch(tool, {"path": str(tmp_path / "f.txt")}, "s", tmp_path)

    assert recorded.get("tool") == "file_write", "the refusal is audited"
    assert recorded.get("tier") == "BLOCK", "reuses the refused/BLOCK audit vocabulary"


def test_ungated_control_tool_survives_a_talk_mode(tmp_path):
    """AXIS-1 fail-open for benign control tools: todo_write is available in EVERY mode, so a
    Talk-mode downgrade must NOT refuse it (only tiered/consequential tools are gated)."""
    mode_state.set_mode("s", "strict_chat")

    class _TodoProbe(_EditProbe):
        @property
        def name(self):
            return "todo_write"

        def is_read_only(self, params):
            return True   # benign control read

    tool = _TodoProbe()
    result, log = _dispatch(tool, {}, "s", tmp_path)
    assert log.error_reason != "mode_unavailable", "todo_write is never mode-refused"


# -- (ii) mid-turn auto->code downgrade: next EXECUTE call CARDS (posture downgrade bites) --------

def test_downgrade_to_code_cards_next_execute(tmp_path):
    mode_state.set_mode("s", "auto")            # EXECUTE would auto-run
    mode_state.set_mode("s", "code")            # live downgrade: code exposes EXECUTE but CARDS it
    tool = _BashProbe()
    result, log = _dispatch(tool, {"command": "git status"}, "s", tmp_path)

    assert result.is_error is True
    assert log.error_reason == "permission_ask_user", "code CARDS the EXECUTE tier (AXIS-2)"
    assert log.error_reason != "mode_unavailable", "code EXPOSES execute -- this is a card, not a refusal"
    assert tool.executed is False, "a carded tool does not execute in this pass"


# -- (iii) mid-turn code->auto upgrade: a previously-carding EDIT auto-runs -----------------------

def test_upgrade_to_auto_makes_previously_carding_edit_auto_run(tmp_path):
    p = str(tmp_path / "f.txt")

    mode_state.set_mode("s", "code")
    tool_carded = _EditProbe()
    _, log_code = _dispatch(tool_carded, {"path": p}, "s", tmp_path)
    assert log_code.error_reason == "permission_ask_user", "CODE cards the EDIT"
    assert tool_carded.executed is False

    mode_state.set_mode("s", "auto")            # live upgrade
    tool_auto = _EditProbe()
    result, log_auto = _dispatch(tool_auto, {"path": p}, "s", tmp_path)
    assert log_auto.error_reason is None, "AUTO auto-runs the EDIT (live-effective upgrade)"
    assert result.is_error is False
    assert tool_auto.executed is True, "the previously-carding EDIT now executes"


# -- (iv) un-switched auto: byte-identical (EDIT auto-runs; nothing refused) ----------------------

def test_unswitched_auto_edit_auto_runs(tmp_path):
    mode_state.set_mode("s", "auto")
    tool = _EditProbe()
    result, log = _dispatch(tool, {"path": str(tmp_path / "f.txt")}, "s", tmp_path)
    assert log.error_reason is None, "un-switched AUTO auto-runs the EDIT (no refusal, no card)"
    assert tool.executed is True


def test_unswitched_auto_read_auto_runs(tmp_path):
    mode_state.set_mode("s", "auto")

    class _ReadProbe(_EditProbe):
        @property
        def name(self):
            return "file_read"

        def is_read_only(self, params):
            return True

    tool = _ReadProbe()
    result, log = _dispatch(tool, {"path": str(tmp_path / "f.txt")}, "s", tmp_path)
    assert log.error_reason is None, "a read auto-runs in AUTO"
    assert tool.executed is True


# -- (v) un-switched auto: the A3 band still consults exactly as before ---------------------------

def test_unswitched_auto_still_consults_a3(tmp_path, monkeypatch):
    """The AXIS-1 gate must pass an AVAILABLE tool through to the A3 consult unchanged -- proven by
    a3_overseer.review being invoked on an un-switched auto EDIT (the promotion band it always
    reviewed). If the new gate short-circuited an available tool, A3 would never be consulted."""
    from server.engine_rebuild.confinement import a3_overseer

    calls = []
    real_result = None

    async def _spy_review(eset, pre, fin, **kw):
        calls.append((pre.tier.name, fin.tier.name))
        # Return an unchanged pass-through so the tool still executes (A3 off-behavior).
        return a3_overseer.A3ReviewResult(decision=fin)

    monkeypatch.setattr(a3_overseer, "review", _spy_review)

    mode_state.set_mode("s", "auto")
    tool = _EditProbe()
    result, log = _dispatch(tool, {"path": str(tmp_path / "f.txt")}, "s", tmp_path)

    assert calls, "A3 review WAS consulted on the un-switched auto EDIT (band unchanged)"
    assert calls[0] == ("ASK_USER", "SAFE_AUTO"), "consulted on the promotion band exactly as before"
    assert tool.executed is True


# =========================================================================== #
# Review folds (2026-07-21): the CQ-named in-flight-card enforcer and the      #
# L2 dark-surface coverage (yolo defaults False, collectible).                 #
# =========================================================================== #

def test_approved_card_redispatch_refused_after_talk_downgrade(tmp_path):
    # CQ finding 1: an Accept re-dispatch for an already-approved card is STILL
    # re-checked against the live mode's AXIS-1 availability (Stage 1.5 runs
    # before the approved_ids skip). A card accepted after a downgrade to a Talk
    # mode must NOT run the tool -- ADR-065 decision 2, a turn is not a snapshot.
    probe = _EditProbe()
    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))
    tu = ToolUseBlock(tool_use_id="tu-approved", name="file_write",
                      input={"path": str(tmp_path / "x.txt")})
    ctx = ToolContext(session_id="s-redispatch", agent_id="a",
                      working_dir=str(tmp_path))
    mode_state.set_mode("s-redispatch", "strict_chat")   # downgraded mid-pause
    result, log = asyncio.run(dispatch_tool_use(
        tu, ctx, {"file_write": probe}, eng, approved_ids={"tu-approved"},
    ))
    assert probe.executed is False                        # never ran
    assert result.is_error is True
    assert log.error_reason == "mode_unavailable"         # the AXIS-1 refusal, not a card


def test_yolo_mode_flag_defaults_false_collectible(tmp_path, monkeypatch):
    # L2 dark surface: tests/test_yolo_default_false.py owns this property but
    # cannot COLLECT (pre-existing bespoke-loader vs Python 3.14). This is the
    # collectible pin: _load_yolo_mode returns False when the config is absent
    # AND when the flag is absent -- yolo NEVER defaults True (LA 2026-04-23).
    from server.routes import stream_request_parser as srp
    from server.routes.shared_state import state as _state
    monkeypatch.setattr(_state, "relay_dir", str(tmp_path))
    assert srp._load_yolo_mode() is False                 # no config file at all
    (tmp_path / "config.json").write_text(
        json.dumps({"feature_flags": {}}), encoding="utf-8")
    assert srp._load_yolo_mode() is False                 # flag absent
    (tmp_path / "config.json").write_text(
        json.dumps({"feature_flags": {"agentic_auto_approve": True}}), encoding="utf-8")
    assert srp._load_yolo_mode() is True                  # explicit opt-in still honored
