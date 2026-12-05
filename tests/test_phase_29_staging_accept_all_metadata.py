"""
Phase 29: Staging Accept-All Undo Metadata — Regression Tests

Covers same-file multi-patch bulk accept behavior to ensure per-change
undo metadata is preserved (call-id keyed) and conflict handling remains safe.
"""

from datetime import datetime
from pathlib import Path

from server.engine.staging import ChangeStatus, StagedFileChange, StagingArea


def _make_change(
    *,
    session_id: str,
    project_root: Path,
    rel_path: str,
    original_content: str,
    staged_content: str,
    call_id: str,
) -> StagedFileChange:
    abs_path = (project_root / rel_path).resolve()
    return StagedFileChange(
        filepath=rel_path,
        absolute_path=str(abs_path),
        original_content=original_content,
        staged_content=staged_content,
        change_type="modify",
        status=ChangeStatus.PENDING,
        session_id=session_id,
        tool_call_id=call_id,
        tool_name="patch_file",
        diff_data=None,
        stats={"additions": 1, "deletions": 0},
        created_at=datetime.now().isoformat(),
    )


def test_accept_all_metadata_preserves_per_change_undo_for_same_file(tmp_path):
    project_root = tmp_path
    rel_path = "src/example.txt"
    abs_path = project_root / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text("base\n", encoding="utf-8")

    staging = StagingArea(session_id="session-1", project_root=project_root)

    change_1 = _make_change(
        session_id="session-1",
        project_root=project_root,
        rel_path=rel_path,
        original_content="base\n",
        staged_content="base\nfirst\n",
        call_id="call_1",
    )
    change_2 = _make_change(
        session_id="session-1",
        project_root=project_root,
        rel_path=rel_path,
        original_content="base\nfirst\n",
        staged_content="base\nfirst\nsecond\n",
        call_id="call_2",
    )

    ok1, _ = staging.stage(change_1)
    ok2, _ = staging.stage(change_2)
    assert ok1 is True
    assert ok2 is True

    accepted_count, undo_map, undo_map_by_call_id, accepted_records, errors = staging.accept_all_with_metadata()

    assert accepted_count == 2
    assert errors == []
    assert [rec["call_id"] for rec in accepted_records] == ["call_1", "call_2"]

    # Canonical, collision-free mapping for same-file multi-edit batches.
    assert set(undo_map_by_call_id.keys()) == {"call_1", "call_2"}
    assert undo_map_by_call_id["call_1"]["checkpoint_msg_id"] == "call_1"
    assert undo_map_by_call_id["call_2"]["checkpoint_msg_id"] == "call_2"

    # Backward-compatible filepath map still collapses to the final accepted call.
    assert undo_map[rel_path]["checkpoint_msg_id"] == "call_2"

    assert abs_path.read_text(encoding="utf-8") == "base\nfirst\nsecond\n"
    assert staging.get_pending_count() == 0


def test_accept_all_metadata_reports_conflict_without_losing_success_metadata(tmp_path):
    project_root = tmp_path
    rel_path = "src/conflict.txt"
    abs_path = project_root / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text("base\n", encoding="utf-8")

    staging = StagingArea(session_id="session-2", project_root=project_root)

    change_ok = _make_change(
        session_id="session-2",
        project_root=project_root,
        rel_path=rel_path,
        original_content="base\n",
        staged_content="base\nfirst\n",
        call_id="call_ok",
    )
    # Intentionally stale base content for call_conflict (built from old disk state).
    change_conflict = _make_change(
        session_id="session-2",
        project_root=project_root,
        rel_path=rel_path,
        original_content="base\n",
        staged_content="base\nsecond\n",
        call_id="call_conflict",
    )

    ok1, _ = staging.stage(change_ok)
    ok2, _ = staging.stage(change_conflict)
    assert ok1 is True
    assert ok2 is True

    accepted_count, undo_map, undo_map_by_call_id, accepted_records, errors = staging.accept_all_with_metadata()

    assert accepted_count == 1
    assert len(accepted_records) == 1
    assert accepted_records[0]["call_id"] == "call_ok"
    assert "call_ok" in undo_map_by_call_id
    assert "call_conflict" not in undo_map_by_call_id

    assert len(errors) == 1
    assert "Conflict detected" in errors[0]

    # Disk should contain only the successfully accepted first change.
    assert abs_path.read_text(encoding="utf-8") == "base\nfirst\n"
    assert undo_map[rel_path]["checkpoint_msg_id"] == "call_ok"
