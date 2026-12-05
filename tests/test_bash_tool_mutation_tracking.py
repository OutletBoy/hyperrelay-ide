"""Slice 12c integration -- BashTool.execute emits FileEditRecord for file mutations."""
from __future__ import annotations

from pathlib import Path

from server.engine_rebuild.edit_log import get_default_edit_log
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.bash_tool import BashTool


def _make_ctx(working_dir: str, session_id: str) -> ToolContext:
    return ToolContext(session_id=session_id, agent_id="a1", working_dir=working_dir)


def test_bash_create_via_echo_records_create(tmp_path: Path):
    log = get_default_edit_log()
    session = "test-slice12c-bash-create"
    log._records.pop(session, None)
    ctx = _make_ctx(str(tmp_path), session)
    BashTool().execute({"command": "echo created > new_via_bash.txt"}, ctx)
    target = (tmp_path / "new_via_bash.txt").resolve()
    assert target.exists()
    records = log.all_records_for_session(session)
    assert any(r.path == str(target) and r.is_create for r in records)
    log._records.pop(session, None)


def test_bash_no_op_emits_zero_records(tmp_path: Path):
    log = get_default_edit_log()
    session = "test-slice12c-bash-noop"
    log._records.pop(session, None)
    ctx = _make_ctx(str(tmp_path), session)
    BashTool().execute({"command": "echo nothing-changes"}, ctx)
    records = log.all_records_for_session(session)
    assert records == []
    log._records.pop(session, None)


def test_bash_delete_records_delete(tmp_path: Path):
    (tmp_path / "doomed.txt").write_text("bye")
    log = get_default_edit_log()
    session = "test-slice12c-bash-delete"
    log._records.pop(session, None)
    ctx = _make_ctx(str(tmp_path), session)
    BashTool().execute({"command": "rm doomed.txt"}, ctx)
    target = (tmp_path / "doomed.txt").resolve()
    assert not target.exists()
    records = log.all_records_for_session(session)
    assert any(r.path == str(target) and r.operation == "delete" for r in records)
    log._records.pop(session, None)
