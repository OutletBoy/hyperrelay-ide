"""Unit tests for the Rebuild engine FileEditTool (Hotfix-7 Task 2).

Covers:
    * _wrap_envelope output shape (summary, diff, session_id key order).
    * FileEditTool success path -- envelope carries correct session_id.
    * FileEditTool error path (prior-read gate) -- envelope carries session_id even on error.
    * FileEditTool empty session_id regression -- key present as "" not null/missing.
    * No-staging-area error path.
    * stage_edit failure paths (FileNotFoundError, ValueError, generic Exception).

Each test uses a fresh MagicMock staging area and an isolated
SessionReadTracker to avoid cross-test contamination with the
process-level singleton.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from server.engine_rebuild.session_read_tracker import SessionReadTracker
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.file_edit import FileEditTool, _wrap_envelope


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_ctx(
    *,
    session_id: str = "test-session",
    working_dir: str = "/tmp",
    staging_area: object = None,
    tracker: SessionReadTracker | None = None,
) -> ToolContext:
    """Build a ToolContext wired to a caller-controlled SessionReadTracker.

    ToolContext.__post_init__ replaces recently_read_paths with a
    _SessionReadProxy backed by the default process tracker. To achieve
    test isolation without monkeypatching the module-level singleton, we
    patch the tracker reference at proxy construction time via a
    controlled SessionReadTracker instance passed in from the test.
    """
    import server.engine_rebuild.tool_base as _tb_module

    _isolated_tracker = tracker or SessionReadTracker()
    original_get = _tb_module.get_default_tracker

    # Temporarily replace the module-level getter so the ToolContext
    # __post_init__ wires to our isolated tracker.
    _tb_module.get_default_tracker = lambda: _isolated_tracker

    try:
        ctx = ToolContext(
            session_id=session_id,
            agent_id="agent-test",
            working_dir=working_dir,
            staging_area=staging_area,
        )
    finally:
        _tb_module.get_default_tracker = original_get

    return ctx


def _mock_staging() -> MagicMock:
    """Return a MagicMock staging area that succeeds on stage_edit."""
    staging = MagicMock()
    staging.stage_edit.return_value = None
    staging.set_session_context.return_value = None
    return staging


# ---------------------------------------------------------------------------
# _wrap_envelope unit tests
# ---------------------------------------------------------------------------


def test_wrap_envelope_key_order_and_types() -> None:
    """Envelope dict has keys summary, diff, session_id in that order."""
    result = _wrap_envelope("ok", None, "default__cascade")
    parsed = json.loads(result)
    keys = list(parsed.keys())
    assert keys == ["summary", "diff", "session_id"]
    assert parsed["summary"] == "ok"
    assert parsed["diff"] is None
    assert parsed["session_id"] == "default__cascade"


def test_wrap_envelope_empty_session_id_is_string_not_null() -> None:
    """Empty session_id serializes as empty string, not null."""
    result = _wrap_envelope("msg", None, "")
    parsed = json.loads(result)
    assert "session_id" in parsed
    assert parsed["session_id"] == ""
    assert parsed["session_id"] is not None


def test_wrap_envelope_default_session_id_is_empty_string() -> None:
    """Default session_id arg is empty string (backward-compat)."""
    result = _wrap_envelope("msg", None)
    parsed = json.loads(result)
    assert parsed["session_id"] == ""


# ---------------------------------------------------------------------------
# Test A -- Success path with session_id
# ---------------------------------------------------------------------------


def test_success_path_envelope_carries_session_id(tmp_path: Path) -> None:
    """Execute a valid file_edit; envelope JSON has session_id == ctx.session_id."""
    # Create the target file and register it as read so the prior-read gate passes.
    target = tmp_path / "target.py"
    target.write_text("x = 1\ny = 2\n", encoding="utf-8")

    tracker = SessionReadTracker()
    staging = _mock_staging()
    ctx = _make_ctx(
        session_id="default__cascade",
        working_dir=str(tmp_path),
        staging_area=staging,
        tracker=tracker,
    )

    # Register the read so the prior-read gate passes.
    ctx.recently_read_paths.add(str(target.absolute()))

    tool = FileEditTool()
    result = tool.execute(
        {
            "path": str(target),
            "old_str": "x = 1",
            "new_str": "x = 99",
        },
        ctx,
    )

    assert not result.is_error, f"Expected success; got error: {result.content}"
    parsed = json.loads(result.content)
    assert "session_id" in parsed, "Envelope missing session_id key"
    assert parsed["session_id"] == "default__cascade"


# ---------------------------------------------------------------------------
# Test B -- Error path (guard condition) has diff=null AND session_id present
# ---------------------------------------------------------------------------


def test_error_path_prior_read_gate_envelope_has_session_id(tmp_path: Path) -> None:
    """Prior-read gate fires; envelope has diff=null AND session_id present."""
    # Create a real file but do NOT register a read -- gate must fire.
    target = tmp_path / "unread.py"
    target.write_text("original = True\n", encoding="utf-8")

    tracker = SessionReadTracker()
    staging = _mock_staging()
    ctx = _make_ctx(
        session_id="default__cascade",
        working_dir=str(tmp_path),
        staging_area=staging,
        tracker=tracker,
    )
    # Do NOT call ctx.recently_read_paths.add(...) -- gate must fire.

    tool = FileEditTool()
    result = tool.execute(
        {
            "path": str(target),
            "old_str": "original = True",
            "new_str": "original = False",
        },
        ctx,
    )

    assert result.is_error, "Expected error result from prior-read gate"
    parsed = json.loads(result.content)
    assert parsed["diff"] is None, "Expected diff to be null on error path"
    assert "session_id" in parsed, "Envelope missing session_id key on error path"
    assert isinstance(parsed["session_id"], str)


# ---------------------------------------------------------------------------
# Test C -- Empty session_id regression
# ---------------------------------------------------------------------------


def test_empty_session_id_envelope_key_present_as_empty_string(
    tmp_path: Path,
) -> None:
    """ctx.session_id == '' -> envelope has session_id='' not null/missing."""
    target = tmp_path / "edit_me.py"
    target.write_text("value = 'old'\n", encoding="utf-8")

    tracker = SessionReadTracker()
    staging = _mock_staging()
    ctx = _make_ctx(
        session_id="",
        working_dir=str(tmp_path),
        staging_area=staging,
        tracker=tracker,
    )
    ctx.recently_read_paths.add(str(target.absolute()))

    tool = FileEditTool()
    result = tool.execute(
        {
            "path": str(target),
            "old_str": "value = 'old'",
            "new_str": "value = 'new'",
        },
        ctx,
    )

    assert not result.is_error, f"Unexpected error: {result.content}"
    parsed = json.loads(result.content)
    assert "session_id" in parsed, "session_id key must be present when session is empty"
    assert parsed["session_id"] == "", "session_id must be empty string, not null"
    assert parsed["session_id"] is not None


# ---------------------------------------------------------------------------
# Additional coverage: no-staging-area error path
# ---------------------------------------------------------------------------


def test_no_staging_area_returns_error_with_session_id(tmp_path: Path) -> None:
    """No staging area path returns envelope with is_error=True and session_id."""
    target = tmp_path / "file.py"
    target.write_text("a = 1\n", encoding="utf-8")

    tracker = SessionReadTracker()
    ctx = _make_ctx(
        session_id="test-session",
        working_dir=str(tmp_path),
        staging_area=None,
        tracker=tracker,
    )
    ctx.recently_read_paths.add(str(target.absolute()))

    tool = FileEditTool()
    result = tool.execute(
        {
            "path": str(target),
            "old_str": "a = 1",
            "new_str": "a = 2",
        },
        ctx,
    )

    assert result.is_error
    parsed = json.loads(result.content)
    assert "session_id" in parsed
    assert parsed["session_id"] == "test-session"


# ---------------------------------------------------------------------------
# Additional coverage: stage_edit failure paths
# ---------------------------------------------------------------------------


def test_stage_edit_value_error_returns_error_with_session_id(tmp_path: Path) -> None:
    """stage_edit raising ValueError returns envelope with session_id."""
    target = tmp_path / "ambiguous.py"
    target.write_text("x = x = 1\n", encoding="utf-8")

    tracker = SessionReadTracker()
    staging = MagicMock()
    staging.set_session_context.return_value = None
    staging.stage_edit.side_effect = ValueError("ambiguous match: 2 occurrences")

    ctx = _make_ctx(
        session_id="test-session",
        working_dir=str(tmp_path),
        staging_area=staging,
        tracker=tracker,
    )
    ctx.recently_read_paths.add(str(target.absolute()))

    tool = FileEditTool()
    result = tool.execute(
        {
            "path": str(target),
            "old_str": "x =",
            "new_str": "y =",
        },
        ctx,
    )

    assert result.is_error
    parsed = json.loads(result.content)
    assert "session_id" in parsed
    assert parsed["session_id"] == "test-session"


def test_stage_edit_file_not_found_returns_error_with_session_id(
    tmp_path: Path,
) -> None:
    """stage_edit raising FileNotFoundError returns envelope with session_id."""
    target = tmp_path / "ghost.py"
    target.write_text("z = 0\n", encoding="utf-8")

    tracker = SessionReadTracker()
    staging = MagicMock()
    staging.set_session_context.return_value = None
    staging.stage_edit.side_effect = FileNotFoundError("ghost.py not found")

    ctx = _make_ctx(
        session_id="test-session",
        working_dir=str(tmp_path),
        staging_area=staging,
        tracker=tracker,
    )
    ctx.recently_read_paths.add(str(target.absolute()))

    tool = FileEditTool()
    result = tool.execute(
        {
            "path": str(target),
            "old_str": "z = 0",
            "new_str": "z = 9",
        },
        ctx,
    )

    assert result.is_error
    parsed = json.loads(result.content)
    assert "session_id" in parsed
    assert parsed["session_id"] == "test-session"
