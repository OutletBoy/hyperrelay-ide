from server.checkpoint_engine import CheckpointManager


def _checkpoint_entry(message_id: str, file_path: str, *, existed: bool, reverse_patch: str, timestamp: int):
    return {
        "timestamp": timestamp,
        "message_id": message_id,
        "files": [
            {
                "path": file_path,
                "mode": "dual",
                "backup_ref": f"{message_id}.bak",
                "existed": existed,
                "reverse_patch": reverse_patch,
            }
        ],
    }


def test_preview_create_then_update_reports_delete(tmp_path):
    manager = CheckpointManager(str(tmp_path))

    manager._ledger = [
        _checkpoint_entry(
            "msg_create",
            "notes/task-auth.md",
            existed=False,
            reverse_patch="",
            timestamp=1000,
        ),
        _checkpoint_entry(
            "msg_update",
            "notes/task-auth.md",
            existed=True,
            reverse_patch="+new line\n-old line",
            timestamp=2000,
        ),
    ]

    impact = manager.preview_rollback_by_ids(["msg_create", "msg_update"])

    assert len(impact) == 1
    assert impact[0]["file"] == "notes/task-auth.md"
    assert impact[0]["action"] == "DELETE"
    assert impact[0]["stats"] == ""


def test_preview_multiple_updates_aggregates_patch_stats(tmp_path):
    manager = CheckpointManager(str(tmp_path))

    manager._ledger = [
        _checkpoint_entry(
            "msg_update_1",
            "src/example.py",
            existed=True,
            reverse_patch="+a\n-b\n+c",
            timestamp=1000,
        ),
        _checkpoint_entry(
            "msg_update_2",
            "src/example.py",
            existed=True,
            reverse_patch="+d\n-e\n-f",
            timestamp=2000,
        ),
    ]

    impact = manager.preview_rollback_by_ids(["msg_update_1", "msg_update_2"])

    assert len(impact) == 1
    assert impact[0]["file"] == "src/example.py"
    assert impact[0]["action"] == "REVERT"
    assert impact[0]["stats"] == "+3 -3"


def test_only_canonical_chat_artifact_markdown_is_unexcluded(tmp_path):
    manager = CheckpointManager(str(tmp_path))

    valid_artifact = tmp_path / ".pinpals" / "chat_abc12345" / "task-auth.md"
    valid_artifact.parent.mkdir(parents=True, exist_ok=True)
    valid_artifact.write_text("# task", encoding="utf-8")

    noncanonical_chat_artifact = tmp_path / ".pinpals" / "chat_alpha" / "task-auth.md"
    noncanonical_chat_artifact.parent.mkdir(parents=True, exist_ok=True)
    noncanonical_chat_artifact.write_text("# task", encoding="utf-8")

    internal_markdown = tmp_path / ".pinpals" / "sre_prompts" / "default.md"
    internal_markdown.parent.mkdir(parents=True, exist_ok=True)
    internal_markdown.write_text("prompt", encoding="utf-8")

    assert manager._is_excluded(valid_artifact) is False
    assert manager._is_excluded(noncanonical_chat_artifact) is True
    assert manager._is_excluded(internal_markdown) is True
