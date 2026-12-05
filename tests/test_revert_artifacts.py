from pathlib import Path

from server.engine.artifacts import get_artifact_registry
from server.engine.revert_artifacts import apply_artifact_revert_plan, build_artifact_revert_plan


def _artifact_message(tool_id: str, tool_name: str, artifact_ref: str) -> dict:
    return {
        "id": f"msg_{tool_id}",
        "role": "assistant",
        "content": [
            {"type": "tool_use", "id": tool_id, "tool": tool_name},
            {"type": "tool_result", "tool_use_id": tool_id, "artifacts": [artifact_ref]},
        ],
    }


def test_build_plan_deletes_dead_artifacts_not_kept(tmp_path):
    project_root = tmp_path / "project"
    workspace_root = tmp_path / "workspace"
    project_root.mkdir()
    workspace_root.mkdir()

    chat_id = "chat_abc12345"
    chat_dir = project_root / ".pinpals" / chat_id
    chat_dir.mkdir(parents=True)

    delete_file = chat_dir / "task-delete.md"
    keep_file = chat_dir / "task-keep.md"
    delete_file.write_text("# delete", encoding="utf-8")
    keep_file.write_text("# keep", encoding="utf-8")

    dead_messages = [
        _artifact_message("call_del", "create_artifact", f".pinpals/{chat_id}/{delete_file.name}"),
        _artifact_message("call_keep", "create_artifact", f".pinpals/{chat_id}/{keep_file.name}"),
    ]
    kept_messages = [
        _artifact_message("call_keep2", "update_artifact", f".pinpals/{chat_id}/{keep_file.name}"),
    ]

    plan = build_artifact_revert_plan(
        dead_messages=dead_messages,
        kept_messages=kept_messages,
        project_root=str(project_root),
        workspace_root=str(workspace_root),
        candidate_chat_ids=[chat_id],
    )

    assert plan["count"] == 1
    assert len(plan["files"]) == 1
    assert Path(plan["files"][0]).name == delete_file.name
    assert plan["artifacts"][0]["action"] == "DELETE"


def test_build_plan_ignores_non_artifact_tool_results(tmp_path):
    project_root = tmp_path / "project"
    workspace_root = tmp_path / "workspace"
    project_root.mkdir()
    workspace_root.mkdir()

    chat_id = "chat_abc12345"
    chat_dir = project_root / ".pinpals" / chat_id
    chat_dir.mkdir(parents=True)
    (chat_dir / "task-ignore.md").write_text("# ignore", encoding="utf-8")

    dead_messages = [
        _artifact_message("call_write", "write_file", f".pinpals/{chat_id}/task-ignore.md"),
    ]

    plan = build_artifact_revert_plan(
        dead_messages=dead_messages,
        kept_messages=[],
        project_root=str(project_root),
        workspace_root=str(workspace_root),
        candidate_chat_ids=[chat_id],
    )

    assert plan["count"] == 0
    assert plan["files"] == []


def test_build_plan_rejects_paths_outside_chat_artifact_dir(tmp_path):
    project_root = tmp_path / "project"
    workspace_root = tmp_path / "workspace"
    project_root.mkdir()
    workspace_root.mkdir()

    chat_id = "chat_abc12345"
    (project_root / ".pinpals" / chat_id).mkdir(parents=True)
    outside_file = project_root / "outside.md"
    outside_file.write_text("# outside", encoding="utf-8")

    dead_messages = [
        _artifact_message("call_bad", "create_artifact", str(outside_file)),
    ]

    plan = build_artifact_revert_plan(
        dead_messages=dead_messages,
        kept_messages=[],
        project_root=str(project_root),
        workspace_root=str(workspace_root),
        candidate_chat_ids=[chat_id],
    )

    assert plan["count"] == 0
    assert plan["files"] == []


def test_apply_plan_deletes_files_and_prunes_registry(tmp_path):
    chat_dir = tmp_path / ".pinpals" / "chat_abc12345"
    chat_dir.mkdir(parents=True)

    artifact_file = chat_dir / "task-auth.md"
    artifact_file.write_text("# Auth", encoding="utf-8")

    registry = get_artifact_registry(chat_dir)
    artifact_id = registry.register("task", "Auth", artifact_file.name)

    result = apply_artifact_revert_plan({"files": [artifact_file]})

    assert result["deleted_count"] == 1
    assert result["registry_entries_removed"] == 1
    assert result["errors"] == []
    assert not artifact_file.exists()

    refreshed_registry = get_artifact_registry(chat_dir)
    assert refreshed_registry.resolve(id=artifact_id) is None


def test_apply_plan_prunes_registry_even_if_file_already_missing(tmp_path):
    chat_dir = tmp_path / ".pinpals" / "chat_abc12345"
    chat_dir.mkdir(parents=True)

    artifact_file = chat_dir / "task-auth.md"
    artifact_file.write_text("# Auth", encoding="utf-8")

    registry = get_artifact_registry(chat_dir)
    artifact_id = registry.register("task", "Auth", artifact_file.name)
    artifact_file.unlink()

    result = apply_artifact_revert_plan({"files": [artifact_file]})

    assert result["deleted_count"] == 0
    assert result["registry_entries_removed"] == 1
    assert result["errors"] == []

    refreshed_registry = get_artifact_registry(chat_dir)
    assert refreshed_registry.resolve(id=artifact_id) is None
