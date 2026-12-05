import hashlib
import json
from pathlib import Path

from server.core.session_manager import SessionManager


def _write_workspace_chat(relay_dir: Path, project_root: Path, chat_file: str, messages: list[dict]) -> None:
    workspace_id = hashlib.md5(str(project_root.resolve()).encode("utf-8")).hexdigest()
    chat_dir = relay_dir / "workspaces" / workspace_id / "chats"
    chat_dir.mkdir(parents=True, exist_ok=True)
    (chat_dir / chat_file).write_text(json.dumps(messages, indent=2), encoding="utf-8")


def test_same_chat_filename_in_different_projects_gets_distinct_sessions(tmp_path):
    relay_dir = tmp_path / "relay"
    relay_dir.mkdir(parents=True, exist_ok=True)

    project_a = tmp_path / "ProjectA"
    project_b = tmp_path / "ProjectB"
    project_a.mkdir()
    project_b.mkdir()

    chat_file = "t8.6.json"
    _write_workspace_chat(relay_dir, project_a, chat_file, [{"id": "a1", "sender": "User", "message": "A"}])
    _write_workspace_chat(relay_dir, project_b, chat_file, [{"id": "b1", "sender": "User", "message": "B"}])

    manager = SessionManager(relay_dir=str(relay_dir))

    session_a = manager.get_or_create_session_for_chat(chat_file=chat_file, project_path=str(project_a))
    session_b = manager.get_or_create_session_for_chat(chat_file=chat_file, project_path=str(project_b))

    assert session_a.session_id != session_b.session_id
    assert str(session_a.project_id) == str(project_a.resolve())
    assert str(session_b.project_id) == str(project_b.resolve())
    assert manager.get_session_id_for_chat(chat_file, str(project_a)) == session_a.session_id
    assert manager.get_session_id_for_chat(chat_file, str(project_b)) == session_b.session_id


def test_rename_chat_file_is_project_scoped(tmp_path):
    relay_dir = tmp_path / "relay"
    relay_dir.mkdir(parents=True, exist_ok=True)

    project_a = tmp_path / "ProjectA"
    project_b = tmp_path / "ProjectB"
    project_a.mkdir()
    project_b.mkdir()

    old_chat = "shared.json"
    new_chat = "renamed.json"
    _write_workspace_chat(relay_dir, project_a, old_chat, [{"id": "a1", "sender": "User", "message": "A"}])
    _write_workspace_chat(relay_dir, project_b, old_chat, [{"id": "b1", "sender": "User", "message": "B"}])

    manager = SessionManager(relay_dir=str(relay_dir))
    session_a = manager.get_or_create_session_for_chat(chat_file=old_chat, project_path=str(project_a))
    session_b = manager.get_or_create_session_for_chat(chat_file=old_chat, project_path=str(project_b))

    assert manager.rename_chat_file(old_chat, new_chat, str(project_a)) is True

    assert manager.get_session_id_for_chat(new_chat, str(project_a)) == session_a.session_id
    assert manager.get_session_id_for_chat(old_chat, str(project_b)) == session_b.session_id
    assert manager.get_session_id_for_chat(new_chat, str(project_b)) is None
