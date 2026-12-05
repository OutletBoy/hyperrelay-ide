import json
from pathlib import Path

from server.engine.checkpoint_manager import CheckpointManager


def _make_manager(checkpoints_dir: Path) -> CheckpointManager:
    """Build a lightweight CheckpointManager instance without full __init__."""
    mgr = CheckpointManager.__new__(CheckpointManager)
    mgr.checkpoints_dir = checkpoints_dir
    mgr.chat_file = "test.json"
    mgr.state = {
        "current_checkpoint": 0,
        "current_manifest": None,
        "goal": "",
        "last_updated": None,
        "last_checkpoint_message_count": None,
    }
    return mgr


def _write_checkpoint(checkpoints_dir: Path, filename: str, cp_num: int, raw_messages: list) -> None:
    payload = {
        "checkpoint_number": cp_num,
        "timestamp": "2026-01-01T00:00:00",
        "manifest": "<SESSION_MANIFEST>test</SESSION_MANIFEST>",
        "raw_messages": raw_messages,
        "facts": [],
        "message_count": len(raw_messages),
        "goal": "test",
        "source_chat": "test.json",
    }
    (checkpoints_dir / filename).write_text(json.dumps(payload), encoding="utf-8")


def test_read_checkpoint_supports_zero_padded_filename(tmp_path):
    mgr = _make_manager(tmp_path)
    _write_checkpoint(
        tmp_path,
        "checkpoint_001.json",
        1,
        [{"id": "msg_1", "timestamp": "2026-01-01T00:00:01"}],
    )

    cp = mgr.read_checkpoint(1)

    assert cp is not None
    assert cp["checkpoint_number"] == 1


def test_preview_invalidation_matches_embedded_tool_result_id(tmp_path):
    mgr = _make_manager(tmp_path)
    _write_checkpoint(
        tmp_path,
        "checkpoint_1.json",
        1,
        [
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_result", "tool_use_id": "call_abc123", "content": "done"}
                ],
            }
        ],
    )

    preview = mgr.preview_checkpoint_invalidation(["call_abc123"])

    assert preview["count"] == 1
    assert preview["checkpoints"] == ["Checkpoint 1"]


def test_preview_invalidation_matches_timestamp_fallback_without_ids(tmp_path):
    mgr = _make_manager(tmp_path)
    _write_checkpoint(
        tmp_path,
        "checkpoint_1.json",
        1,
        [{"role": "assistant", "timestamp": "2026-01-01T10:00:00", "content": "legacy"}],
    )

    preview = mgr.preview_checkpoint_invalidation(
        [],
        dead_messages=[{"timestamp": "2026-01-01T10:00:00"}],
    )

    assert preview["count"] == 1


def test_invalidate_deletes_checkpoint_and_raw_backup_variants(tmp_path):
    mgr = _make_manager(tmp_path)
    mgr.state["current_checkpoint"] = 1
    mgr.state["current_manifest"] = "manifest"

    _write_checkpoint(
        tmp_path,
        "checkpoint_001.json",
        1,
        [{"role": "assistant", "timestamp": "2026-01-01T10:00:00", "content": "legacy"}],
    )
    (tmp_path / "backup_pre_1.json").write_text("{}", encoding="utf-8")
    (tmp_path / "raw_backup_0.json").write_text("{}", encoding="utf-8")
    (tmp_path / "raw_backup_1.json").write_text("{}", encoding="utf-8")

    deleted = mgr.invalidate_checkpoints_for_messages(
        [],
        dead_messages=[{"timestamp": "2026-01-01T10:00:00"}],
    )

    assert deleted == 1
    assert not (tmp_path / "checkpoint_001.json").exists()
    assert not (tmp_path / "backup_pre_1.json").exists()
    assert not (tmp_path / "raw_backup_0.json").exists()
    assert not (tmp_path / "raw_backup_1.json").exists()
    assert mgr.state["current_checkpoint"] == 0
    assert mgr.state["current_manifest"] is None
    assert mgr.state["last_checkpoint_message_count"] is None
    assert (tmp_path / "state.json").exists()


def test_invalidate_rolls_back_state_and_message_count_to_last_valid_checkpoint(tmp_path):
    mgr = _make_manager(tmp_path)
    mgr.state["current_checkpoint"] = 2
    mgr.state["current_manifest"] = "manifest"

    _write_checkpoint(
        tmp_path,
        "checkpoint_001.json",
        1,
        [
            {"id": "msg_1", "timestamp": "2026-01-01T09:59:59"},
            {"id": "msg_2", "timestamp": "2026-01-01T09:59:58"},
        ],
    )
    _write_checkpoint(
        tmp_path,
        "checkpoint_002.json",
        2,
        [{"id": "msg_dead", "timestamp": "2026-01-01T10:00:00"}],
    )

    deleted = mgr.invalidate_checkpoints_for_messages(
        [],
        dead_messages=[{"timestamp": "2026-01-01T10:00:00"}],
    )

    assert deleted == 1
    assert (tmp_path / "checkpoint_001.json").exists()
    assert not (tmp_path / "checkpoint_002.json").exists()
    assert mgr.state["current_checkpoint"] == 1
    assert mgr.state["current_manifest"] == "<SESSION_MANIFEST>test</SESSION_MANIFEST>"
    assert mgr.state["last_checkpoint_message_count"] == 2


def test_clear_all_checkpoints_resets_state_and_deletes_archives(tmp_path):
    mgr = _make_manager(tmp_path)
    mgr.state["current_checkpoint"] = 2
    mgr.state["current_manifest"] = "manifest"
    mgr.state["last_checkpoint_message_count"] = 3

    _write_checkpoint(tmp_path, "checkpoint_001.json", 1, [{"id": "msg_1"}])
    _write_checkpoint(tmp_path, "checkpoint_002.json", 2, [{"id": "msg_2"}])
    (tmp_path / "backup_pre_1.json").write_text("{}", encoding="utf-8")
    (tmp_path / "raw_backup_0.json").write_text("{}", encoding="utf-8")
    (tmp_path / "raw_backup_1.json").write_text("{}", encoding="utf-8")

    cleared = mgr.clear_all_checkpoints(reason="test")

    assert cleared == 2
    assert not (tmp_path / "checkpoint_001.json").exists()
    assert not (tmp_path / "checkpoint_002.json").exists()
    assert not (tmp_path / "backup_pre_1.json").exists()
    assert not (tmp_path / "raw_backup_0.json").exists()
    assert not (tmp_path / "raw_backup_1.json").exists()
    assert mgr.state["current_checkpoint"] == 0
    assert mgr.state["current_manifest"] is None
    assert mgr.state["last_checkpoint_message_count"] is None
    assert (tmp_path / "state.json").exists()


def test_list_checkpoints_sorts_numerically(tmp_path):
    mgr = _make_manager(tmp_path)

    _write_checkpoint(tmp_path, "checkpoint_10.json", 10, [{"id": "msg_10"}])
    _write_checkpoint(tmp_path, "checkpoint_2.json", 2, [{"id": "msg_2"}])

    checkpoints = mgr.list_checkpoints()

    assert [cp.get("checkpoint_number") for cp in checkpoints] == [2, 10]
