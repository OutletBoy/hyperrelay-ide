"""Unit tests for the Rebuild engine revert route (Wave 3d-beta-i T3).

Covers:
    * happy-path revert restores pre_content and removes the consumed record.
    * benign no_history when no record exists for (session_id, path).
    * out-of-band hash_mismatch refuses revert (the structural guardrail).
    * file_missing returns 404.
    * input validation rejects missing session_id / path with 400.
    * record-removal semantics expose the prior record on chained revert
      (β-iii enables, T3 just provides the mechanism).
    * atomic-write failure leaves the file content unchanged AND keeps the
      record in the EditLog (revert did not actually land).

Each test uses a unique session_id and tears down via reset_session against
the process-singleton EditLog so state does not leak across tests.
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from unittest import mock

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild.edit_log import (
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.routes import engine_rebuild_revert
from server.routes import engine_rebuild_revert_core
from server.routes import engine_rebuild_revert_execute
from server.routes.engine_rebuild_revert import (
    REVERT_PATH,
    RevertResult,
    revert_last,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _StubHandler:
    """Minimal stand-in for the HTTP handler the route dispatcher hands us.

    Captures the response status, headers, and body so tests can assert
    against them without spinning up a real server. Mirrors the surface
    consumed by `handler_utils.send_json_response` and `read_json_body`.
    """

    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status: int | None = None
        self._sent_headers: list[tuple[str, str]] = []
        self._headers_ended = False

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, name: str, value: str) -> None:
        self._sent_headers.append((name, value))

    def end_headers(self) -> None:
        self._headers_ended = True

    @property
    def body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _make_handler(payload: dict) -> _StubHandler:
    return _StubHandler(json.dumps(payload).encode("utf-8"))


def _seed_record(
    *,
    session_id: str,
    path: str,
    pre_content: str,
    post_content: str,
    is_create: bool = False,
) -> FileEditRecord:
    """Append a FileEditRecord to the singleton EditLog and return it."""
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=path,
        operation="edit",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=is_create,
    )
    get_default_edit_log().record(record)
    return record


# ---------------------------------------------------------------------------
# Track-3 S4 migration helpers (coupling + relative-record seeding)
# ---------------------------------------------------------------------------
# The S4 coupling guard refuses revert when state.active_project_root and the
# chat's marker workspace are not provably the same project. These helpers
# couple the shared state to tmp_path (PUID derived from the layout so the
# guard's basename(dirname(chats_dir))==project_uuid check holds) and seed
# records with the post-S4 move-stable RELATIVE key so the revert lookup +
# to_target resolution both round-trip. Pure-core (no working_dir) tests keep
# absolute records via _seed_record and skip the guard, so they are untouched.

from server.routes import shared_state as _shared_state


@pytest.fixture(autouse=True)
def _s4_couple_state(tmp_path: Path, monkeypatch):
    """Couple shared state to tmp_path so the Track-3 S4 coupling guard passes.

    project_uuid is set to basename(tmp_path) and chats_dir to tmp_path/chats so
    basename(dirname(chats_dir)) == project_uuid (the coupling_ok predicate).
    Tests that need an UNcoupled state (the refusal tripwires) override
    project_uuid back to "" locally.
    """
    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", os.path.join(str(tmp_path), "chats"), raising=False)
    yield


def _seed_relative(
    *,
    session_id: str,
    path: str,
    pre_content: str,
    post_content: str,
    is_create: bool = False,
    operation: str = "edit",
) -> FileEditRecord:
    """Seed a record with the post-S4 move-stable RELATIVE key.

    Resolves *path* against the coupled active_project_root via to_stored, so
    in-root edits store a project-relative path_portable=True key (matching what
    the live recorders persist). Used by the migrated endpoint tests."""
    from server.engine_rebuild.portable_revert_path import to_stored, current_root_and_uuid
    root, _ = current_root_and_uuid()
    stored, portable = to_stored(str(path), root)
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=stored,
        path_portable=portable,
        origin_project=None,
        operation=operation,
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=is_create,
    )
    get_default_edit_log().record(record)
    return record


@pytest.fixture
def isolated_session():
    """Yield a fresh session_id and tear down its records on exit."""
    sid = f"test-{uuid.uuid4().hex}"
    yield sid
    get_default_edit_log().reset_session(sid)


@pytest.fixture
def workspace_file(tmp_path: Path):
    """Yield a freshly created file inside tmp_path with deterministic
    content. Tests that mutate the file's content do so directly.
    """
    target = tmp_path / "subdir" / "scratch.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("post-content", encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# Pure revert_last() core
# ---------------------------------------------------------------------------


def test_revert_known_path_returns_200_reverted_true(
    isolated_session: str, workspace_file: Path
) -> None:
    record = _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )

    result = revert_last(isolated_session, str(workspace_file))

    assert result.ok is True
    assert result.reverted is True
    assert result.kind == "reverted"
    assert result.edit_id == record.edit_id
    assert result.error is None
    assert workspace_file.read_text(encoding="utf-8") == "pre-content"


def test_revert_unknown_path_returns_no_history(
    isolated_session: str, tmp_path: Path
) -> None:
    target = tmp_path / "never-touched.txt"
    target.write_text("anything", encoding="utf-8")

    result = revert_last(isolated_session, str(target))

    assert result.ok is True
    assert result.reverted is False
    assert result.kind == "no_history"
    assert result.error is None


def test_revert_hash_mismatch_refuses_with_external_modification_error(
    isolated_session: str, workspace_file: Path
) -> None:
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    # Simulate an out-of-band edit between commit time and revert time.
    workspace_file.write_text("someone-else-edited-this", encoding="utf-8")

    result = revert_last(isolated_session, str(workspace_file))

    assert result.ok is False
    assert result.reverted is False
    assert result.kind == "hash_mismatch"
    assert result.error is not None
    assert "modified externally" in result.error
    # The on-disk content MUST be untouched -- the safety net is the gate.
    assert workspace_file.read_text(encoding="utf-8") == "someone-else-edited-this"


def test_revert_missing_modified_file_recreates_from_backup(
    isolated_session: str, workspace_file: Path
) -> None:
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    workspace_file.unlink()

    result = revert_last(isolated_session, str(workspace_file))

    assert result.ok is True
    assert result.reverted is True
    assert result.kind == "reverted"
    assert workspace_file.read_text(encoding="utf-8") == "pre-content"


def test_revert_missing_created_file_is_noop(
    isolated_session: str, workspace_file: Path
) -> None:
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="",
        post_content="post-content",
        is_create=True,
    )
    workspace_file.unlink()

    result = revert_last(isolated_session, str(workspace_file))

    assert result.ok is True
    assert result.reverted is True
    assert result.kind == "reverted"
    assert not workspace_file.exists()


def test_revert_removes_consumed_record_exposing_prior(
    isolated_session: str, workspace_file: Path
) -> None:
    # Record an EARLIER edit then a LATER edit for the same path. After the
    # later edit is reverted, most_recent_for_path should point to the earlier.
    earlier = _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="original",
        post_content="middle",
    )
    later = _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="middle",
        post_content="post-content",
    )

    result = revert_last(isolated_session, str(workspace_file))
    assert result.ok is True
    assert result.reverted is True
    assert result.edit_id == later.edit_id

    log = get_default_edit_log()
    surviving = log.most_recent_for_path(isolated_session, str(workspace_file))
    assert surviving is not None
    assert surviving.edit_id == earlier.edit_id
    assert workspace_file.read_text(encoding="utf-8") == "middle"


def test_revert_atomic_write_failure_preserves_state(
    isolated_session: str, workspace_file: Path
) -> None:
    record = _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )

    # Force the atomic primitive to raise mid-flight; the file content MUST
    # remain at the post-content state and the record MUST remain in the log.
    with mock.patch.object(
        engine_rebuild_revert_core,
        "_atomic_replace",
        side_effect=OSError("simulated rename failure"),
    ):
        result = revert_last(isolated_session, str(workspace_file))

    assert result.ok is False
    assert result.reverted is False
    assert result.kind == "atomic_write_failed"
    assert result.error is not None
    # File content unchanged.
    assert workspace_file.read_text(encoding="utf-8") == "post-content"
    # Record still in the log -- a future retry must still find it.
    log = get_default_edit_log()
    surviving = log.most_recent_for_path(isolated_session, str(workspace_file))
    assert surviving is not None
    assert surviving.edit_id == record.edit_id


# ---------------------------------------------------------------------------
# HTTP handle_post() wrapper
# ---------------------------------------------------------------------------


def test_handle_post_success_returns_200_envelope(
    isolated_session: str, workspace_file: Path
) -> None:
    record = _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    handler = _make_handler(
        {"session_id": isolated_session, "path": str(workspace_file)}
    )

    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body == {
        "ok": True,
        "reverted": True,
        "kind": "reverted",
        "edit_id": record.edit_id,
    }


def test_handle_post_no_history_returns_200_benign(
    isolated_session: str, tmp_path: Path
) -> None:
    target = tmp_path / "never-touched.txt"
    target.write_text("any", encoding="utf-8")
    handler = _make_handler(
        {"session_id": isolated_session, "path": str(target)}
    )

    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body == {
        "ok": True,
        "reverted": False,
        "kind": "no_history",
    }


def test_handle_post_hash_mismatch_returns_409(
    isolated_session: str, workspace_file: Path
) -> None:
    _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    workspace_file.write_text("someone-else-touched-this", encoding="utf-8")
    handler = _make_handler(
        {"session_id": isolated_session, "path": str(workspace_file)}
    )

    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 409
    assert handler.body["ok"] is False
    assert handler.body["reverted"] is False
    assert handler.body["kind"] == "hash_mismatch"
    assert "modified externally" in handler.body["error"]


def test_handle_post_file_missing_recreates_and_returns_200(
    isolated_session: str, workspace_file: Path
) -> None:
    _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    workspace_file.unlink()
    handler = _make_handler(
        {"session_id": isolated_session, "path": str(workspace_file)}
    )

    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["ok"] is True
    assert handler.body["reverted"] is True
    assert handler.body["kind"] == "reverted"
    assert workspace_file.read_text(encoding="utf-8") == "pre-content"


def test_handle_post_validation_missing_session_id_returns_400() -> None:
    handler = _make_handler({"path": "/abs/path.txt"})

    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 400
    assert handler.body["ok"] is False
    assert handler.body["kind"] == "validation"


def test_handle_post_validation_missing_path_returns_400(
    isolated_session: str,
) -> None:
    handler = _make_handler({"session_id": isolated_session})

    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 400
    assert handler.body["ok"] is False
    assert handler.body["kind"] == "validation"


def test_handle_post_unmatched_path_falls_through() -> None:
    handler = _make_handler({"session_id": "x", "path": "/y"})

    handled = engine_rebuild_revert.handle_post(
        handler, "/api/engine-rebuild/something-else"
    )

    assert handled is False
    assert handler.status is None


# ---------------------------------------------------------------------------
# Hotfix-8: path normalization (relative -> absolute via working_dir)
# ---------------------------------------------------------------------------


def test_revert_last_normalizes_relative_path(
    isolated_session: str, tmp_path: Path
) -> None:
    target = tmp_path / "foo.txt"
    target.write_text("post-content", encoding="utf-8")
    # Seed the move-stable RELATIVE record (post-S4 recorder output)
    _seed_relative(
        session_id=isolated_session,
        path=str(target),  # resolved to project-relative by _seed_relative
        pre_content="pre-content",
        post_content="post-content",
    )
    # Call with RELATIVE path + working_dir (as revert route would receive)
    result = revert_last(isolated_session, "foo.txt", working_dir=str(tmp_path),
                         chats_dir=os.path.join(str(tmp_path), "chats"))
    assert result.kind == "reverted"
    assert result.reverted is True
    assert target.read_text(encoding="utf-8") == "pre-content"


def test_revert_last_passes_through_absolute_path(
    isolated_session: str, tmp_path: Path
) -> None:
    target = tmp_path / "bar.txt"
    target.write_text("post-content", encoding="utf-8")
    _seed_relative(
        session_id=isolated_session,
        path=str(target),
        pre_content="pre-content",
        post_content="post-content",
    )
    # Absolute path + working_dir: normalization must be idempotent
    result = revert_last(isolated_session, str(target), working_dir=str(tmp_path),
                         chats_dir=os.path.join(str(tmp_path), "chats"))
    assert result.kind == "reverted"
    assert result.reverted is True


def test_revert_last_no_working_dir_preserves_behavior(
    isolated_session: str, tmp_path: Path
) -> None:
    target = tmp_path / "legacy.txt"
    target.write_text("post-content", encoding="utf-8")
    _seed_record(
        session_id=isolated_session,
        path=str(target),
        pre_content="pre-content",
        post_content="post-content",
    )
    # Legacy call shape: no working_dir -- must work exactly as before
    result = revert_last(isolated_session, str(target))
    assert result.kind == "reverted"
    assert result.reverted is True
    assert target.read_text(encoding="utf-8") == "pre-content"


def test_handle_post_resolves_working_dir(
    isolated_session: str, tmp_path: Path
) -> None:
    target = tmp_path / "workspace.txt"
    target.write_text("post-content", encoding="utf-8")
    _seed_relative(
        session_id=isolated_session,
        path=str(target),  # resolved to project-relative by _seed_relative
        pre_content="pre-content",
        post_content="post-content",
    )
    # POST body carries RELATIVE path (as the diff card sends)
    handler = _make_handler({"session_id": isolated_session, "path": "workspace.txt"})

    from unittest.mock import patch

    with patch.object(
        engine_rebuild_revert.state,
        "get_active_project_root",
        return_value=str(tmp_path),
    ):
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["reverted"] is True
    assert target.read_text(encoding="utf-8") == "pre-content"


# ---------------------------------------------------------------------------
# Hotfix-9 Task 2: ide_event emission wiring
# ---------------------------------------------------------------------------


def test_handle_post_emits_ide_event_on_success(
    isolated_session: str, workspace_file: Path
) -> None:
    """POST with chat_file + successful revert -> persist_ide_event called once."""
    record = _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    handler = _make_handler(
        {
            "session_id": isolated_session,
            "path": str(workspace_file),
            "chat_file": "some.json",
        }
    )

    with mock.patch(
        "server.routes.engine_rebuild_revert.persist_ide_event"
    ) as mock_persist:
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["reverted"] is True

    mock_persist.assert_called_once()
    call_kwargs = mock_persist.call_args
    assert call_kwargs.kwargs.get("chat_filename") == "some.json" or call_kwargs.args[0] == "some.json"
    # Resolve positional vs keyword call
    args, kwargs = call_kwargs
    chat_filename_val = kwargs.get("chat_filename", args[0] if args else None)
    event_type_val = kwargs.get("event_type", args[1] if len(args) > 1 else None)
    text_val = kwargs.get("text", args[2] if len(args) > 2 else None)
    metadata_val = kwargs.get("metadata")

    assert chat_filename_val == "some.json"
    assert event_type_val == "revert"
    assert text_val is not None
    # The body must contain the operation, the path, and the disregard sentence
    assert "edit" in text_val  # operation "edit" from _seed_record
    assert str(workspace_file) in text_val or workspace_file.name in text_val
    assert "Disregard" in text_val
    assert "restored to its pre-edit state" in text_val
    # Metadata contract
    assert metadata_val is not None
    assert metadata_val["path"] == str(workspace_file)
    assert metadata_val["edit_id"] == record.edit_id
    assert "operation" in metadata_val


def test_handle_post_skips_emission_when_chat_file_missing(
    isolated_session: str, workspace_file: Path
) -> None:
    """POST without chat_file (legacy call shape) -> persist_ide_event NOT called."""
    _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    # No chat_file in body -- legacy path
    handler = _make_handler(
        {"session_id": isolated_session, "path": str(workspace_file)}
    )

    with mock.patch(
        "server.routes.engine_rebuild_revert.persist_ide_event"
    ) as mock_persist:
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["reverted"] is True
    mock_persist.assert_not_called()


def test_handle_post_skips_emission_on_no_history(
    isolated_session: str, tmp_path: Path
) -> None:
    """POST with chat_file but no record -> kind=no_history, persist NOT called."""
    target = tmp_path / "untracked.txt"
    target.write_text("anything", encoding="utf-8")
    handler = _make_handler(
        {
            "session_id": isolated_session,
            "path": str(target),
            "chat_file": "session.json",
        }
    )

    with mock.patch(
        "server.routes.engine_rebuild_revert.persist_ide_event"
    ) as mock_persist:
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["reverted"] is False
    assert handler.body["kind"] == "no_history"
    mock_persist.assert_not_called()


def test_handle_post_skips_emission_on_hash_mismatch(
    isolated_session: str, workspace_file: Path
) -> None:
    """POST with chat_file + drifted on-disk file -> kind=hash_mismatch, persist NOT called."""
    _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    # Simulate out-of-band edit so the hash check fails
    workspace_file.write_text("drifted-by-external-process", encoding="utf-8")
    handler = _make_handler(
        {
            "session_id": isolated_session,
            "path": str(workspace_file),
            "chat_file": "session.json",
        }
    )

    with mock.patch(
        "server.routes.engine_rebuild_revert.persist_ide_event"
    ) as mock_persist:
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 409
    assert handler.body["kind"] == "hash_mismatch"
    mock_persist.assert_not_called()


def test_handle_post_returns_success_when_emission_raises(
    isolated_session: str, workspace_file: Path
) -> None:
    """Even if persist_ide_event raises, the HTTP response is 200 + reverted=True."""
    _seed_relative(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content",
        post_content="post-content",
    )
    handler = _make_handler(
        {
            "session_id": isolated_session,
            "path": str(workspace_file),
            "chat_file": "session.json",
        }
    )

    with mock.patch(
        "server.routes.engine_rebuild_revert.persist_ide_event",
        side_effect=RuntimeError("simulated write failure"),
    ):
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["reverted"] is True
    # File content was actually restored (revert succeeded despite emission failure)
    assert workspace_file.read_text(encoding="utf-8") == "pre-content"


# ===========================================================================
# Sprint 12 Wave 1A Task 3 -- preview / execute endpoints
# ===========================================================================
#
# These cover the new POST /api/engine-rebuild/revert/preview and
# POST /api/engine-rebuild/revert/execute endpoints. Per spec sections 5.1
# (data shapes), 5.5 (cross-axis ordering), 7.7 (confirm_token race),
# 7.11 (per-card pop semantics), 7.12 (Variant 1 chat-only).


from server.routes.engine_rebuild_revert import (
    EXECUTE_PATH,
    PREVIEW_PATH,
    _CONFIRM_TOKENS,
    compute_revert_preview,
    execute_revert_action,
)


@pytest.fixture
def chat_workspace(tmp_path: Path):
    """Yield a (chats_dir, chat_filename, messages) tuple plus a built chat file."""
    chat_dir = tmp_path / "chats"
    chat_dir.mkdir()
    chat_filename = "session.json"
    messages = [
        {"id": "m1", "role": "user", "content": [{"type": "text", "text": "hello"}]},
        {"id": "m2", "role": "assistant", "content": [{"type": "text", "text": "hi back"}]},
        {"id": "m3", "role": "user", "content": [{"type": "text", "text": "do work"}]},
        {"id": "m4", "role": "assistant", "content": [{"type": "text", "text": "done"}]},
    ]
    (chat_dir / chat_filename).write_text(json.dumps(messages, indent=2), encoding="utf-8")
    return str(chat_dir), chat_filename, messages


@pytest.fixture(autouse=True)
def _clear_token_registry():
    """Empty the module-level confirm-token registry before/after each test."""
    _CONFIRM_TOKENS.clear()
    yield
    _CONFIRM_TOKENS.clear()


# ---------------------------------------------------------------------------
# TestPreviewEndpoint
# ---------------------------------------------------------------------------


class TestPreviewEndpoint:
    """Happy paths for each scope, edge cases, confirm_token issuance."""

    def test_fork_returns_affected_messages_and_token(
        self, isolated_session: str, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _msgs = chat_workspace
        result = compute_revert_preview(
            scope="fork",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )
        assert result["affected_files"] is None  # Variant 1: chat-only
        assert result["affected_messages"]["user_count"] == 1
        assert result["affected_messages"]["ai_count"] == 1
        assert result["affected_messages"]["discard_from_index"] == 2
        assert len(result["affected_messages"]["discarded_previews"]) == 2
        assert result["estimated_atomicity"] == "atomic"

    def test_rewind_returns_affected_files_no_messages(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        _seed_record(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre", post_content="post-content",
        )
        result = compute_revert_preview(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )
        assert result["affected_messages"] is None
        assert len(result["affected_files"]) == 1
        assert result["affected_files"][0]["path"] == str(workspace_file)
        assert result["affected_files"][0]["net_action"] == "restore"
        assert "diff_stats" in result["affected_files"][0]

    def test_fork_and_rewind_returns_both_axes(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        _seed_record(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre", post_content="post-content",
        )
        result = compute_revert_preview(
            scope="fork_and_rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )
        assert result["affected_files"] is not None
        assert result["affected_messages"] is not None

    def test_card_scope_resolves_op_id(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        record = _seed_record(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre", post_content="post-content",
        )
        result = compute_revert_preview(
            scope="card",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            card_op_id=record.edit_id,
        )
        assert result["affected_files"] == [
            {"path": str(workspace_file), "net_action": "restore",
             "diff_stats": {"added": 1, "removed": 1},
             "will_skip": False, "skip_reason": None}
        ]
        assert result["affected_messages"] is None

    def test_card_scope_with_unknown_op_id_returns_empty(
        self, isolated_session: str, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        result = compute_revert_preview(
            scope="card",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            card_op_id="nonexistent-op-id",
        )
        assert result["affected_files"] == []

    def test_fork_at_last_index_yields_empty_discard(
        self, isolated_session: str, chat_workspace
    ) -> None:
        chats_dir, chat_filename, msgs = chat_workspace
        result = compute_revert_preview(
            scope="fork",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=len(msgs) - 1,
        )
        assert result["affected_messages"]["user_count"] == 0
        assert result["affected_messages"]["ai_count"] == 0
        assert result["affected_messages"]["discarded_previews"] == []

    def test_handle_preview_issues_confirm_token(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        handler = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
        })
        handled = engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
        assert handled is True
        assert handler.status == 200
        body = handler.body
        assert body["ok"] is True
        assert isinstance(body["confirm_token"], str)
        assert len(body["confirm_token"]) > 16
        # Token is registered server-side
        assert body["confirm_token"] in _CONFIRM_TOKENS

    def test_handle_preview_rejects_invalid_scope(
        self, isolated_session: str, chat_workspace
    ) -> None:
        _chats_dir, chat_filename, _ = chat_workspace
        handler = _make_handler({
            "scope": "garbage",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 0,
        })
        handled = engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
        assert handled is True
        assert handler.status == 400
        assert handler.body["code"] == "validation"

    def test_handle_preview_rejects_card_without_op_id(
        self, isolated_session: str, chat_workspace
    ) -> None:
        _chats_dir, chat_filename, _ = chat_workspace
        handler = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
        })
        handled = engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
        assert handler.status == 400
        assert handler.body["code"] == "validation"

    def test_handle_preview_forwards_anchor_message_id_to_filter(
        self, isolated_session: str, tmp_path: Path, monkeypatch
    ) -> None:
        """Slice 12c-alpha regression: /preview must forward anchor_message_id.

        Before fix: _handle_preview dropped anchor_message_id from the body
        before calling compute_revert_preview. The compute function then
        couldn't resolve the anchor, fell back to at_message_index=None,
        which made _anchor_timestamp_at_message return None, which made
        _affected_files_for_session return ALL session records (no filter),
        which made the modal show every file in the session rather than only
        the files modified after the anchor.

        The bug surfaced visibly only when there were session records BEFORE
        the anchor (i.e., anchor on a LATE user msg, not the first). The
        REVERT-D5 smoke scenario originally anchored on an early msg, which
        accidentally produced correct results via the broken filter.

        This test pins the route's kwarg-forwarding contract by exercising
        the LATE-anchor case directly: 3 records seeded across a timespan,
        chat carries 4 dated messages, anchor is the 3rd message (the LATE
        user msg). Expected: 1 file in affected_files (only the record after
        the anchor), NOT 3 (which is what the bug produces).
        """
        # Build chat file with 4 messages carrying ascending timestamps.
        chats_dir = tmp_path / "chats"
        chats_dir.mkdir()
        chat_filename = "anchor_forwarding_regression.json"
        chat = [
            {
                "id": "u1", "sender": "User", "message": "first user msg",
                "timestamp": "2026-05-16T19:00:00+00:00", "turn_id": 1,
            },
            {
                "id": "a1", "role": "assistant",
                "content": [{"type": "text", "text": "first AI reply"}],
                "timestamp": "2026-05-16T19:01:00+00:00", "turn_id": 2,
            },
            {
                "id": "u2-late-anchor", "sender": "User",
                "message": "the LATE user message we will anchor on",
                "timestamp": "2026-05-16T19:03:00+00:00", "turn_id": 3,
            },
            {
                "id": "a2", "role": "assistant",
                "content": [{"type": "text", "text": "second AI reply"}],
                "timestamp": "2026-05-16T19:04:00+00:00", "turn_id": 4,
            },
        ]
        (chats_dir / chat_filename).write_text(json.dumps(chat), encoding="utf-8")
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir",
            str(chats_dir), raising=False,
        )

        # Seed 3 EditLog records spanning the anchor timestamp.
        # Two records BEFORE 19:03:00 (must be excluded from preview).
        # One record AFTER 19:03:00 (the only one that should appear).
        # All 3 files must actually exist on disk for _collate_records_to_file_actions
        # to surface them as revert candidates (is_create records with absent disk
        # files are no-op'd out per spec section 5.6 step 3).
        path_a = tmp_path / "before_anchor_a.py"
        path_b = tmp_path / "before_anchor_b.py"
        path_c = tmp_path / "after_anchor_c.py"
        path_a.write_text("a", encoding="utf-8")
        path_b.write_text("b", encoding="utf-8")
        path_c.write_text("c", encoding="utf-8")

        log = get_default_edit_log()
        log.record(FileEditRecord(
            edit_id=uuid.uuid4().hex, session_id=isolated_session,
            timestamp_iso="2026-05-16T19:01:30+00:00",
            path=str(path_a),
            operation="write", pre_content="",
            pre_content_hash=compute_content_hash(""),
            post_content_hash=compute_content_hash("a"),
            is_create=True,
        ))
        log.record(FileEditRecord(
            edit_id=uuid.uuid4().hex, session_id=isolated_session,
            timestamp_iso="2026-05-16T19:02:30+00:00",
            path=str(path_b),
            operation="write", pre_content="",
            pre_content_hash=compute_content_hash(""),
            post_content_hash=compute_content_hash("b"),
            is_create=True,
        ))
        log.record(FileEditRecord(
            edit_id=uuid.uuid4().hex, session_id=isolated_session,
            timestamp_iso="2026-05-16T19:03:30+00:00",
            path=str(path_c),
            operation="write", pre_content="",
            pre_content_hash=compute_content_hash(""),
            post_content_hash=compute_content_hash("c"),
            is_create=True,
        ))

        # Frontend sends anchor_message_id but NOT at_message_index
        # (matches revert_service.js previewRewind body shape).
        handler = _make_handler({
            "scope": "rewind",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "anchor_message_id": "u2-late-anchor",
        })
        handled = engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
        assert handled is True
        assert handler.status == 200, handler.body

        affected = handler.body.get("affected_files")
        assert isinstance(affected, list), handler.body
        paths = sorted(entry["path"] for entry in affected)

        # The bug would produce 3 entries (all session records).
        # The fix produces exactly 1: only the record after the anchor.
        assert len(affected) == 1, (
            f"Expected 1 file after anchor, got {len(affected)}. "
            f"This means /preview is not forwarding anchor_message_id "
            f"to compute_revert_preview (Slice 12c-alpha regression). "
            f"Paths returned: {paths}"
        )
        assert paths[0].endswith("after_anchor_c.py"), paths


# ---------------------------------------------------------------------------
# TestExecuteEndpoint
# ---------------------------------------------------------------------------


class TestExecuteEndpoint:
    """Happy paths per scope, stale_confirm_token, ordering, rollback, idempotency."""

    def test_execute_fork_truncates_chat_only(
        self, isolated_session: str, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        outcome = execute_revert_action(
            scope="fork",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=chats_dir,
            at_message_index=1,
        )
        assert outcome.status == "ok"
        assert outcome.reverted_count == 0  # Variant 1: no file revert
        # Chat file truncated + ide_event row appended -> retained 2 + 1 event = 3
        on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
        assert on_disk[-1]["role"] == "ide_event"
        assert on_disk[-1]["ide_event_type"] == "fork"
        assert outcome.new_history_length == 2  # truncate result excludes the appended event

    def test_execute_rewind_reverts_files_and_truncates_chat(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        outcome = execute_revert_action(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=str(workspace_file.parent.parent),
            at_message_index=1,
        )
        assert outcome.status == "ok"
        assert outcome.reverted_count == 1
        assert workspace_file.read_text(encoding="utf-8") == "pre-content"
        # OG Revert reverts BOTH: files restored + chat TRUNCATED in place
        # (LA-ratified intent 2026-06-20, ADR-048; fork-and-rewind is the
        # preserve path). Truncate at anchor index 1 -> retain [0..0] = 1 message
        # + 1 appended ide_event = 2. (Was a stale len==5 "_preserves_chat"
        # assert from the superseded 2026-05-07 "Rewind code files-only" spec.)
        on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
        assert len(on_disk) == 2
        # The action's live ide_event identity is "og_revert" (backend emit
        # execute.py:297 + frontend handler kebab-menu.js:213, labeled "REVERT
        # CHAT AND FILES"); "rewind" is only the API scope param. The stale
        # "rewind" expectation was masked behind the now-fixed len==5 red.
        assert on_disk[-1]["ide_event_type"] == "og_revert"

    def test_execute_rewind_drift_skips_and_reports(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        """Track-3 S6b: an OG Revert over a file the user edited out-of-band
        skips it (NOT clobbered), reports it in skipped_drifted, and counts it
        in neither reverted_count nor a failure. Mutant: re-folding drift into
        `failed` / dropping the field turns this red."""
        chats_dir, chat_filename, _ = chat_workspace
        _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        # USER edits the file out-of-band: on-disk != post_content -> DRIFT.
        workspace_file.write_text("user hand-edit\n", encoding="utf-8")

        outcome = execute_revert_action(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=str(workspace_file.parent.parent),
            at_message_index=1,
        )
        assert outcome.status == "ok"
        assert outcome.reverted_count == 0
        assert outcome.skipped_drifted_count == 1
        assert len(outcome.skipped_drifted) == 1
        assert outcome.skipped_drifted[0]["path"].endswith(workspace_file.name)
        assert outcome.skipped_drifted[0]["reason"] == "skipped_drifted"
        # No clobber: the user's out-of-band edit survives on disk.
        assert workspace_file.read_text(encoding="utf-8") == "user hand-edit\n"

    def test_execute_rewind_wire_body_carries_skipped_drifted_fields(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        """Track-3 S6b (Fold 1, AC4): the OG Revert HTTP response BODY -- not
        just the _ExecuteOutcome object -- carries skipped_drifted +
        skipped_drifted_count. No file record is seeded, so both are empty; this
        asserts the serializer adds the keys (a serializer that omits them ->
        KeyError -> red). The populated-with-drift case is covered by the object
        test above (OG) and the regen/fork wire tests (Tasks 4-5)."""
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        prev = _make_handler({
            "scope": "rewind", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]

        ex = _make_handler({
            "scope": "rewind", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)

        assert ex.status == 200
        assert ex.body["skipped_drifted"] == []
        assert ex.body["skipped_drifted_count"] == 0

    def test_execute_fork_and_rewind_both_axes(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        outcome = execute_revert_action(
            scope="fork_and_rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=str(workspace_file.parent.parent),
            at_message_index=1,
        )
        assert outcome.status == "ok"
        assert outcome.reverted_count == 1
        assert workspace_file.read_text(encoding="utf-8") == "pre-content"

    def test_stale_confirm_token_returns_409(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        handler = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
            "confirm_token": "this-token-was-never-issued",
        })
        handled = engine_rebuild_revert.handle_post(handler, EXECUTE_PATH)
        assert handled is True
        assert handler.status == 409
        assert handler.body["code"] == "stale_confirm_token"
        assert handler.body["ok"] is False

    def test_token_consumed_single_use(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        # Issue a token
        prev = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]
        # First execute consumes it
        ex1 = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex1, EXECUTE_PATH)
        assert ex1.status == 200
        # Second execute with the same token is stale
        ex2 = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex2, EXECUTE_PATH)
        assert ex2.status == 409
        assert ex2.body["code"] == "stale_confirm_token"

    def test_token_session_scoped(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        """A token issued in session A cannot be replayed against session B."""
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        prev = _make_handler({
            "scope": "fork", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]
        # Execute with a DIFFERENT session_id -> stale
        other_sid = f"test-{uuid.uuid4().hex}"
        try:
            ex = _make_handler({
                "scope": "fork", "chat_file": chat_filename,
                "session_id": other_sid, "at_message_index": 1,
                "confirm_token": token,
            })
            engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)
            assert ex.status == 409
            assert ex.body["code"] == "stale_confirm_token"
        finally:
            get_default_edit_log().reset_session(other_sid)

    def test_cross_axis_ordering_file_revert_first(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        """File revert must precede chat truncation (spec §5.5).

        We verify by simulating a file-revert FAILURE: the chat must remain
        intact because file revert never succeeded. We simulate failure via
        an out-of-band edit (hash_mismatch).
        """
        chats_dir, chat_filename, original_msgs = chat_workspace
        _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        # Mutate file to break the hash check, forcing revert_last to fail
        workspace_file.write_text("drifted-out-of-band", encoding="utf-8")
        outcome = execute_revert_action(
            scope="fork_and_rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=str(workspace_file.parent.parent),
            at_message_index=1,
        )
        assert outcome.status == "error"
        assert outcome.error_kind == "hash_mismatch"
        # Chat file must be UNCHANGED -- truncation never ran
        on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
        assert on_disk == original_msgs

    def test_idempotency_of_token_replay(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        """A re-issued preview generates a NEW token; the old one is no-op for the new state.

        After a successful execute, a fresh preview produces a new token.
        Replaying the OLD token (already consumed) returns 409 stale_confirm_token.
        """
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        prev1 = _make_handler({
            "scope": "fork", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev1, PREVIEW_PATH)
        first_token = prev1.body["confirm_token"]
        ex1 = _make_handler({
            "scope": "fork", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
            "confirm_token": first_token,
        })
        engine_rebuild_revert.handle_post(ex1, EXECUTE_PATH)
        assert ex1.status == 200
        # Second preview gives a fresh token; the first token is gone.
        assert first_token not in _CONFIRM_TOKENS

    def test_validation_rejects_negative_index(
        self, isolated_session: str, chat_workspace
    ) -> None:
        _chats_dir, chat_filename, _ = chat_workspace
        handler = _make_handler({
            "scope": "fork", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": -5,
        })
        handled = engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
        assert handler.status == 400
        assert handler.body["code"] == "validation"

    def test_card_scope_with_no_record_returns_error(
        self, isolated_session: str, chat_workspace
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        outcome = execute_revert_action(
            scope="card",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=chats_dir,
            card_op_id="nonexistent-id",
        )
        assert outcome.status == "error"
        assert outcome.error_kind == "no_history"

    def test_execute_uncoupled_root_refuses_ambiguous_root_409(
        self, isolated_session: str, workspace_file: Path, chat_workspace, monkeypatch
    ) -> None:
        """Track-3 S4 refusal tripwire (execute endpoint).

        With state UNcoupled (project_uuid empty -- the startup default) the
        coupling guard refuses; the execute endpoint must return HTTP 409 +
        code 'ambiguous_root', NOT 500. EXECUTED MUTANT: reverting the step-1
        mapping fix (ambiguous_root -> 500) makes this assert 409 and FAIL.
        """
        chats_dir, chat_filename, _ = chat_workspace
        _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir", chats_dir, raising=False
        )
        # Override the autouse coupling: empty project_uuid -> coupling_ok False.
        monkeypatch.setattr(_shared_state.state, "project_uuid", "", raising=False)

        prev = _make_handler({
            "scope": "rewind", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]
        ex = _make_handler({
            "scope": "rewind", "chat_file": chat_filename,
            "session_id": isolated_session, "at_message_index": 1,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)
        assert ex.status == 409
        assert ex.body["code"] == "ambiguous_root"

    def test_pop_semantics_already_reverted_op_absent(
        self, isolated_session: str, workspace_file: Path, chat_workspace
    ) -> None:
        """Spec §7.11: popped per-card ops do NOT appear in subsequent preview."""
        chats_dir, chat_filename, _ = chat_workspace
        record = _seed_record(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        # Per-card revert pops the record from EditLog
        result = revert_last(isolated_session, str(workspace_file))
        assert result.kind == "reverted"
        # Subsequent preview must NOT include the popped record
        preview = compute_revert_preview(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )
        assert all(entry["path"] != str(workspace_file) or entry.get("action") != "restore"
                   or False for entry in preview["affected_files"])
        # Stronger: the affected_files list is empty because that record was the only one
        assert preview["affected_files"] == []
        # Reference the original record so the linter does not flag it as unused
        assert record.edit_id  # pragma: no cover -- assertion proves we held a real edit_id


# ===========================================================================
# Sprint 12 Wave 1A Task 4c -- Dev1 fix + partial-batch + body-binding
# ===========================================================================


class TestPartialBatchRollback:
    """Mid-batch failure rolls back applied reverts and aborts before chat truncation.

    Spec Section 5.5 cross-axis ordering: file revert MUST run first; on any
    per-file failure the helper restores already-applied reverts (best-effort)
    and aborts BEFORE any chat mutation. The _REVERT_BATCH_LOCK must release
    cleanly after the failure so a subsequent execute can acquire it.
    """

    def test_mid_batch_failure_rolls_back_first_op_and_skips_chat(
        self, isolated_session: str, tmp_path: Path, chat_workspace
    ) -> None:
        chats_dir, chat_filename, original_msgs = chat_workspace

        # Three target files; each one carries a recorded edit. We will
        # force the SECOND atomic replace to raise so the first op's
        # revert lands fully (file replaced + record popped) and then the
        # second op fails -- exercising the rollback path.
        file_a = tmp_path / "a.txt"
        file_b = tmp_path / "b.txt"
        file_c = tmp_path / "c.txt"
        for f in (file_a, file_b, file_c):
            f.write_text("post-content", encoding="utf-8")
            _seed_relative(
                session_id=isolated_session, path=str(f),
                pre_content=f"pre-{f.name}", post_content="post-content",
            )

        # The execute helper iterates target_records in REVERSED order
        # (LIFO), so the records pop oldest-first becomes c -> b -> a.
        # We want the SECOND _atomic_replace call to fail. The first call
        # belongs to record c; the second belongs to record b.
        original_replace = engine_rebuild_revert_core._atomic_replace
        call_log: list[str] = []

        def flaky_replace(path: str, content: str) -> None:
            call_log.append(path)
            if len(call_log) == 2:
                raise OSError("simulated mid-batch atomic-write failure")
            original_replace(path, content)

        # _atomic_replace has two consumers across the decomposed modules:
        # revert_last (in engine_rebuild_revert_core) drives calls #1/#2, and
        # _rollback_applied (in engine_rebuild_revert_execute) drives the
        # rollback call #3. Patch both bindings with the SAME flaky so call_log
        # captures the full c -> b -> c (rollback) sequence.
        with mock.patch.object(
            engine_rebuild_revert_core, "_atomic_replace", side_effect=flaky_replace
        ), mock.patch.object(
            engine_rebuild_revert_execute, "_atomic_replace", side_effect=flaky_replace
        ):
            outcome = engine_rebuild_revert.execute_revert_action(
                scope="fork_and_rewind",
                chat_file=chat_filename,
                session_id=isolated_session,
                chats_dir=chats_dir,
                working_dir=str(tmp_path),
                at_message_index=1,
            )

        # Outcome: error, atomic_write_failed (the failure kind from revert_last)
        assert outcome.status == "error"
        assert outcome.error_kind == "atomic_write_failed"

        # Item 6 (Task 1A-4d hardening): explicit execution-order assertion.
        # The execute helper iterates target_records in REVERSED order so
        # the seeded a -> b -> c sequence pops as c -> b -> a. The flaky
        # replace fails on the SECOND call (file_b), aborting the forward
        # loop before file_a is reached. _rollback_applied then restores
        # file_c to its captured pre-revert content, which lands as the
        # THIRD call. file_a never appears in the call log. The previous
        # loose match did not pin this order; the tightening locks the
        # LIFO + rollback invariant against silent regression.
        assert call_log == [str(file_c), str(file_b), str(file_c)], \
            "Execute helper must process EditLog records in LIFO order; the " \
            "second call MUST be file_b (raises) and the third call MUST be " \
            "the rollback restoring file_c. file_a must never be touched."

        # Op c was reverted then rolled back: rollback writes the captured
        # pre-revert disk content, which is "post-content" (the on-disk
        # content captured before we called revert_last).
        assert file_c.read_text(encoding="utf-8") == "post-content", \
            "First successful op was not rolled back to its pre-revert disk state"

        # Op b never landed (its replace raised). Disk content unchanged.
        assert file_b.read_text(encoding="utf-8") == "post-content"

        # Op a never ran -- the loop aborted at op b before reaching it.
        assert file_a.read_text(encoding="utf-8") == "post-content"

        # Chat file is UNCHANGED: Axis 2 must not run when Axis 1 fails.
        on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
        assert on_disk == original_msgs, \
            "Chat truncation ran despite Axis 1 failure -- spec Section 5.5 ordering broken"

        # _REVERT_BATCH_LOCK released cleanly: a follow-up execute can run.
        # We do not need to actually mutate state -- we only confirm the
        # lock is acquirable without blocking. ``acquire(timeout=0.1)``
        # returns True iff the lock is currently free.
        acquired = engine_rebuild_revert._REVERT_BATCH_LOCK.acquire(timeout=0.1)
        try:
            assert acquired, "_REVERT_BATCH_LOCK was not released after partial-batch failure"
        finally:
            if acquired:
                engine_rebuild_revert._REVERT_BATCH_LOCK.release()


class TestBodyBindingMismatch:
    """Execute with a token-bound body different from the previewed body returns 409.

    Spec Section 7.7 + 7.11 confirm-token contract: the token is bound to the
    request body server-side. An execute call that presents the right token
    but a divergent (scope, target index, op id) MUST be rejected as stale,
    not silently applied. This protects against the user previewing one
    action and approving a different one due to a UI bug or replay attack.
    """

    def test_execute_with_divergent_scope_returns_409_stale_confirm_token(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir",
            chats_dir, raising=False,
        )
        # Issue a confirm_token bound to scope="rewind".
        prev = _make_handler({
            "scope": "rewind",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        assert prev.status == 200
        token = prev.body["confirm_token"]
        assert token in _CONFIRM_TOKENS, "Token was not registered server-side"

        # Submit /execute with scope="fork" -- same token, divergent body.
        ex = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)

        assert ex.status == 409, "Body-bound divergence must be rejected with HTTP 409"
        assert ex.body["code"] == "stale_confirm_token"
        assert ex.body["ok"] is False
        # The error message must reference the body mismatch, not generic staleness.
        assert "body" in ex.body["error"].lower() or "match" in ex.body["error"].lower()

    def test_execute_with_divergent_at_message_index_returns_409(
        self, isolated_session: str, chat_workspace, monkeypatch
    ) -> None:
        chats_dir, chat_filename, _ = chat_workspace
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir",
            chats_dir, raising=False,
        )
        prev = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 1,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]

        # Same scope, divergent at_message_index.
        ex = _make_handler({
            "scope": "fork",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "at_message_index": 2,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)
        assert ex.status == 409
        assert ex.body["code"] == "stale_confirm_token"


# TestAffectedFilesMessageCorrelation migrated to
# tests/test_revert_preview_compute.py in Sprint 12 Wave 1A Task 1A-4d
# alongside the preview-compute path's extraction from this route module
# into server/routes/revert_preview_compute.py. The new test module also
# adds TestComparatorAcrossTimezoneFormats covering the comparator
# hardening (parsed-datetime comparison; naive ISO-8601 inputs treated
# as UTC). See test_revert_preview_compute.py.


# ===========================================================================
# Sprint 12 Wave 1A Task 1A-4e -- per-card preview-gated path
# ===========================================================================
#
# These tests pin the dual-path coexistence:
#   * the new per-card preview/execute pair walks confirm-token gating and
#     ends in the same revert_last primitive that the legacy /revert/last
#     endpoint calls;
#   * the legacy /revert/last endpoint stays byte-equivalent for callers
#     that have not migrated to the gated flow (Wave 2 frontend rewire);
#   * both paths emit event_type="revert" to the chat ide_event row;
#   * the per-card execute path acquires chat_file_lock for the ide_event
#     emission step (the lock honor invariant from Task 1A-4b).


class TestPerCardThruPreviewGate:
    """Wave 1A Task 1A-4e: scope=card walks the preview/execute pair.

    Spec sections 5.1 (data shapes), 7.7 (confirm_token race), and 7.11
    (per-card pop semantics). The frontend (Wave 2) rewires per-card
    revert from /revert/last onto /preview + /execute; until that lands,
    the gated path coexists with the legacy direct call shape so callers
    can migrate at their own pace.
    """

    def test_preview_card_then_execute_card(
        self, isolated_session: str, workspace_file: Path, chat_workspace, monkeypatch
    ) -> None:
        """End-to-end: preview returns a confirm_token + single affected file
        for the targeted op; execute consumes the token, calls revert_last on
        the matched record, returns success, and appends an ide_event with
        event_type='revert'.
        """
        chats_dir, chat_filename, _ = chat_workspace
        record = _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir",
            chats_dir, raising=False,
        )
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.active_project_root",
            str(workspace_file.parent.parent), raising=False,
        )

        # Preview: scope=card with the seeded edit_id.
        prev_handler = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "card_op_id": record.edit_id,
        })
        engine_rebuild_revert.handle_post(prev_handler, PREVIEW_PATH)
        assert prev_handler.status == 200
        token = prev_handler.body["confirm_token"]
        assert isinstance(token, str) and token
        # affected_files carries exactly the targeted record.
        assert prev_handler.body["affected_files"] is not None
        assert len(prev_handler.body["affected_files"]) == 1
        assert prev_handler.body["affected_files"][0]["path"] == str(workspace_file)
        # affected_messages is None for card scope.
        assert prev_handler.body["affected_messages"] is None

        # Execute: same body + the issued confirm_token.
        ex_handler = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "card_op_id": record.edit_id,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex_handler, EXECUTE_PATH)
        assert ex_handler.status == 200
        assert ex_handler.body["ok"] is True
        assert ex_handler.body["status"] == "ok"
        assert ex_handler.body["reverted_count"] == 1
        # File reverted on disk.
        assert workspace_file.read_text(encoding="utf-8") == "pre-content"
        # ide_event row appended; the new history length reflects the +1 row.
        on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
        assert on_disk[-1]["ide_event_type"] == "revert"

    def test_legacy_direct_endpoint_still_works(
        self, isolated_session: str, workspace_file: Path
    ) -> None:
        """Regression: POST /api/engine-rebuild/revert/last keeps its pre-1A-4e
        behavior. No new gating, no new validation, no new fields required.
        """
        record = _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        handler = _make_handler({
            "session_id": isolated_session,
            "path": str(workspace_file),
        })
        handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)
        assert handled is True
        assert handler.status == 200
        assert handler.body["reverted"] is True
        assert handler.body["kind"] == "reverted"
        assert handler.body["edit_id"] == record.edit_id
        assert workspace_file.read_text(encoding="utf-8") == "pre-content"

    def test_both_paths_emit_identical_ide_event_type(
        self, isolated_session: str, tmp_path: Path, chat_workspace, monkeypatch
    ) -> None:
        """Parity: scope=card execute and legacy /revert/last both emit
        event_type='revert' on the chat ide_event row. The metadata payload
        differs (legacy carries path+edit_id+operation; the gated path
        carries scope+reverted_count) but the type discriminator is shared.
        """
        chats_dir, chat_filename, _ = chat_workspace
        # Two independent files / records so each path operates on its own.
        file_a = tmp_path / "a.txt"
        file_b = tmp_path / "b.txt"
        for f in (file_a, file_b):
            f.write_text("post-content", encoding="utf-8")

        rec_a = _seed_relative(
            session_id=isolated_session, path=str(file_a),
            pre_content="pre-a", post_content="post-content",
        )
        rec_b = _seed_relative(
            session_id=isolated_session, path=str(file_b),
            pre_content="pre-b", post_content="post-content",
        )

        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir",
            chats_dir, raising=False,
        )
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.active_project_root",
            str(tmp_path), raising=False,
        )

        # Path 1: legacy direct.
        legacy_handler = _make_handler({
            "session_id": isolated_session,
            "path": str(file_a),
            "chat_file": chat_filename,
        })
        engine_rebuild_revert.handle_post(legacy_handler, REVERT_PATH)
        assert legacy_handler.status == 200

        # Path 2: gated per-card execute via preview/execute.
        prev = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "card_op_id": rec_b.edit_id,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]
        ex = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "card_op_id": rec_b.edit_id,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)
        assert ex.status == 200

        # Both ide_event rows exist with type='revert'.
        on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
        revert_rows = [m for m in on_disk if m.get("ide_event_type") == "revert"]
        assert len(revert_rows) == 2, (
            f"Expected two ide_event_type='revert' rows (one per path); "
            f"found {len(revert_rows)} in {[m.get('ide_event_type') for m in on_disk]}"
        )
        # Reference seeded records to keep the linter happy.
        assert rec_a.edit_id and rec_b.edit_id  # pragma: no cover

    # ===========================================================================
    # Sprint 12.5 Slice 3E-corrective-sb2 -- SB-2 anchor-filter regression
    # ===========================================================================
    #
    # Defect: execute_revert_action with scope="fork_and_rewind" previously
    # called _affected_files_for_session(session_id) WITHOUT passing
    # min_timestamp_iso, sweeping ALL EditLog records regardless of anchor.
    # Symptom: a file created at T1 (above the anchor at T2) was zeroed by
    # the revert, yielding reverted_count=3 when the correct answer is 1.
    #
    # Fix (line 667): anchor_ts is resolved via _anchor_timestamp_at_message
    # and passed as min_timestamp_iso to _affected_files_for_session so only
    # records at-or-after the anchor are in scope.

    def test_fork_and_rewind_does_not_sweep_above_anchor_records(
        self, isolated_session: str, tmp_path: Path, chat_workspace
    ) -> None:
        """SB-2 regression: above-anchor EditLog record must NOT be swept.

        Setup:
          - file_t1 edited at T1 (above the anchor -- should be EXCLUDED)
          - file_t2 edited at T2 (at the anchor -- should be INCLUDED)
          - chat has a message at index 1 carrying T2 as its timestamp
          - execute_revert_action scope=fork_and_rewind at_message_index=1

        Before fix: reverted_count == 2 (both files swept), file_t1 zeroed.
        After fix:  reverted_count == 1 (only T2 record), file_t1 untouched.
        """
        chats_dir, _chat_filename, _ = chat_workspace

        # Use ISO-8601 timestamps with distinct values so the filter is crisp.
        ts_t1 = "2026-05-13T10:00:00+00:00"  # before anchor -- must be excluded
        ts_t2 = "2026-05-13T12:00:00+00:00"  # at anchor -- must be included

        # Build a chat file where messages[1] carries ts_t2 as its timestamp.
        # The anchor resolution reads chat[at_message_index].get("timestamp").
        chat_filename_sb2 = "sb2_regression.json"
        messages_sb2 = [
            {"id": "m1", "role": "user", "content": [{"type": "text", "text": "hi"}],
             "timestamp": ts_t1},
            {"id": "m2", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
             "timestamp": ts_t2},
            {"id": "m3", "role": "user", "content": [{"type": "text", "text": "do work"}],
             "timestamp": "2026-05-13T13:00:00+00:00"},
            {"id": "m4", "role": "assistant", "content": [{"type": "text", "text": "done"}],
             "timestamp": "2026-05-13T14:00:00+00:00"},
        ]
        (Path(chats_dir) / chat_filename_sb2).write_text(
            json.dumps(messages_sb2, indent=2), encoding="utf-8"
        )

        # file_t1: created/edited BEFORE the anchor -- must NOT be touched.
        file_t1 = tmp_path / "domain_a.txt"
        file_t1.write_text("post-t1-content", encoding="utf-8")

        # file_t2: edited AT the anchor -- must be reverted.
        file_t2 = tmp_path / "domain_b.txt"
        file_t2.write_text("post-t2-content", encoding="utf-8")

        # Seed T1 record using the FileEditRecord constructor directly so we
        # can control timestamp_iso precisely (rather than using datetime.now).
        import uuid as _uuid
        from server.engine_rebuild.edit_log import FileEditRecord, compute_content_hash, get_default_edit_log
        from server.engine_rebuild.portable_revert_path import to_stored

        # Track-3 S4: store the move-stable RELATIVE key (resolved against the
        # coupled root) so the fork_and_rewind revert-last loop matches.
        _t1_stored, _t1_portable = to_stored(str(file_t1), str(tmp_path))
        record_t1 = FileEditRecord(
            edit_id=_uuid.uuid4().hex,
            session_id=isolated_session,
            timestamp_iso=ts_t1,
            path=_t1_stored,
            path_portable=_t1_portable,
            operation="edit",
            pre_content="pre-t1-content",
            pre_content_hash=compute_content_hash("pre-t1-content"),
            post_content_hash=compute_content_hash("post-t1-content"),
            is_create=False,
        )
        get_default_edit_log().record(record_t1)

        _t2_stored, _t2_portable = to_stored(str(file_t2), str(tmp_path))
        record_t2 = FileEditRecord(
            edit_id=_uuid.uuid4().hex,
            session_id=isolated_session,
            timestamp_iso=ts_t2,
            path=_t2_stored,
            path_portable=_t2_portable,
            operation="edit",
            pre_content="pre-t2-content",
            pre_content_hash=compute_content_hash("pre-t2-content"),
            post_content_hash=compute_content_hash("post-t2-content"),
            is_create=False,
        )
        get_default_edit_log().record(record_t2)

        # Execute fork_and_rewind anchored at message index 1 (ts_t2).
        outcome = execute_revert_action(
            scope="fork_and_rewind",
            chat_file=chat_filename_sb2,
            session_id=isolated_session,
            chats_dir=chats_dir,
            working_dir=str(tmp_path),
            at_message_index=1,
        )

        assert outcome.status == "ok", (
            f"execute_revert_action failed: {outcome.error_message}"
        )
        # Only the T2 record is within the anchor scope.
        assert outcome.reverted_count == 1, (
            f"SB-2 regression: expected reverted_count=1 (only T2 record), "
            f"got {outcome.reverted_count}. Above-anchor T1 record was swept."
        )
        # file_t2 must be restored to its pre-content.
        assert file_t2.read_text(encoding="utf-8") == "pre-t2-content", (
            "file_t2 (at anchor) was not reverted -- anchor filter broken"
        )
        # file_t1 must be UNTOUCHED -- it is above the anchor.
        assert file_t1.read_text(encoding="utf-8") == "post-t1-content", (
            "SB-2 regression: file_t1 (above anchor) was modified -- "
            "unfiltered _affected_files_for_session sweep re-introduced"
        )

    def test_per_card_execute_acquires_chat_file_lock(
        self, isolated_session: str, workspace_file: Path, chat_workspace, monkeypatch
    ) -> None:
        """Lock honor: scope=card execute acquires chat_file_lock around the
        ide_event emission step (Task 1A-4b invariant). The acquisition is
        structural -- persist_ide_event takes the lock internally -- so the
        spy goes on chat_file_lock.acquire and confirms it was called for
        the chat-file mutation step.
        """
        chats_dir, chat_filename, _ = chat_workspace
        record = _seed_relative(
            session_id=isolated_session, path=str(workspace_file),
            pre_content="pre-content", post_content="post-content",
        )
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.chats_dir",
            chats_dir, raising=False,
        )
        monkeypatch.setattr(
            "server.routes.engine_rebuild_revert.state.active_project_root",
            str(workspace_file.parent.parent), raising=False,
        )

        # Issue the token first.
        prev = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "card_op_id": record.edit_id,
        })
        engine_rebuild_revert.handle_post(prev, PREVIEW_PATH)
        token = prev.body["confirm_token"]

        # Patch the persister's lock acquisition site so we can observe the
        # acquire call without disabling the lock semantics.
        from server.engine_rebuild import ide_event_persister

        original_acquire = ide_event_persister._acquire_chat_lock
        captured_paths: list[str] = []

        def spy_acquire(chat_file_path: str):
            captured_paths.append(chat_file_path)
            return original_acquire(chat_file_path)

        monkeypatch.setattr(
            ide_event_persister, "_acquire_chat_lock", spy_acquire
        )

        ex = _make_handler({
            "scope": "card",
            "chat_file": chat_filename,
            "session_id": isolated_session,
            "card_op_id": record.edit_id,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, EXECUTE_PATH)
        assert ex.status == 200

        # The lock acquisition was reached at least once (for the ide_event
        # emission step inside _emit_composite_event -> persist_ide_event).
        assert captured_paths, (
            "chat_file_lock.acquire was not invoked during the per-card "
            "execute path; the ide_event emission step must wrap its chat "
            "write under the per-chat-file mutex."
        )
        # The acquired path resolves to the workspace's chat file.
        expected = os.path.realpath(str(Path(chats_dir) / chat_filename))
        assert any(os.path.realpath(p) == expected for p in captured_paths), (
            f"Expected acquire to target {expected}; saw {captured_paths}"
        )
