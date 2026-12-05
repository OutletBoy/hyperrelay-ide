"""Integration tests for the Sprint 12.6 Slice 10 Fork+Rewind backend route
``server/routes/engine_rebuild_revert.py::_handle_fork_and_rewind``.

The new endpoint composes the Slice 8 redux-engine file revert with the
Slice 9 fork creation under one batch lock. Tests exercise the wire-level
HTTP surface (raw _StubHandler dispatch through ``handle_post``) the same
way ``test_fork_route.py`` and ``test_regenerate_endpoint.py`` do, so the
assertion shapes stay consistent across the Sprint 12.6 phase-C routes.

Coverage:
  * Happy path -- preview issues a token; the new route consumes it,
    reverts the affected file via the redux engine, creates the fork chat,
    writes the parent-chat ``fork_and_rewind`` ide_event, returns the
    combined envelope.
  * Atomicity -- when fork creation raises after the revert axis lands,
    the route returns HTTP 500 with code ``partial_state`` and the body
    enumerates the partial outcome (``revert_succeeded=True``,
    ``reverted_count``, ``fork_failed``).
  * Validation -- missing or malformed fields (parent_chat_id,
    anchor_message_id, session_id, at_message_index, confirm_token)
    return HTTP 400 with code ``validation``.
  * Token scope -- a confirm_token issued for ``scope=rewind`` is
    refused on the Fork+Rewind route with HTTP 409 ``stale_confirm_token``.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest import mock

import pytest

from server.engine_rebuild.edit_log import (
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.core.chat_io import load_chat_messages
from server.routes import engine_rebuild_revert
from server.routes import engine_rebuild_revert_execute
from server.routes import engine_rebuild_revert_fork
from server.routes.engine_rebuild_revert import (
    FORK_AND_REWIND_PATH,
    PREVIEW_PATH,
)


# ---------------------------------------------------------------------------
# Test helpers (mirror tests/test_fork_route.py + test_regenerate_endpoint.py)
# ---------------------------------------------------------------------------


class _StubHandler:
    """Minimal stand-in for the HTTP handler the dispatcher hands the route."""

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


def _make_message(*, role: str, text: str, msg_index: int, when: datetime) -> dict:
    return {
        "id": f"msg_{msg_index:06d}",
        "role": role,
        "content": [{"type": "text", "text": text}],
        "timestamp": when.isoformat(),
        "turn_id": msg_index,
    }


def _write_chat(chats_dir: Path, filename: str, messages: list) -> Path:
    path = chats_dir / filename
    path.write_text(json.dumps(messages, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _seed_edit_record(
    *,
    session_id: str,
    path: str,
    pre_content: str,
    post_content: str,
    when: datetime,
    is_create: bool = False,
) -> FileEditRecord:
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=when.isoformat(),
        path=path,
        operation="edit" if not is_create else "write",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=is_create,
    )
    get_default_edit_log().record(record)
    return record


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


from server.routes import shared_state as _shared_state


@pytest.fixture(autouse=True)
def _s4_couple_state(tmp_path: Path, monkeypatch):
    """Track-3 S4: couple shared state so the fork-and-rewind coupling guard
    passes. Records resolve in-place via to_target (absolute); the guard needs
    project_uuid == basename(dirname(chats_dir)) where chats_dir == tmp_path/chats."""
    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", os.path.join(str(tmp_path), "chats"), raising=False)
    yield


@pytest.fixture
def isolated_session() -> str:
    sid = f"slice10-fnr-{uuid.uuid4().hex}"
    yield sid
    get_default_edit_log().reset_session(sid)


@pytest.fixture
def isolated_chats_dir(tmp_path: Path):
    target = tmp_path / "chats"
    target.mkdir()
    # _resolve_chats_dir is consumed by the preview handler (in the _execute
    # leaf) AND _handle_fork_and_rewind (in the _fork leaf); patch both bindings
    # so the whole fork_and_rewind flow sees the temp dir.
    with mock.patch.object(
        engine_rebuild_revert_execute, "_resolve_chats_dir", return_value=str(target)
    ), mock.patch.object(
        engine_rebuild_revert_fork, "_resolve_chats_dir", return_value=str(target)
    ):
        yield target


@pytest.fixture
def isolated_working_dir(tmp_path: Path):
    target = tmp_path / "workspace"
    target.mkdir()
    with mock.patch.object(
        engine_rebuild_revert_execute, "_resolve_working_dir", return_value=str(target)
    ):
        yield target


def _seeded_chat_and_file(
    chats_dir: Path,
    working_dir: Path,
    session_id: str,
    chat_filename: str = "parent-chat.json",
):
    """Stand up a parent chat with 4 messages and one workspace file
    whose post-edit content lives on disk, with the EditLog record
    seeded so the revert axis has something to roll back. Returns
    (chat_path, anchor_msg_id, target_file_path)."""
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=1)
    t2 = t0 + timedelta(seconds=2)
    t3 = t0 + timedelta(seconds=3)
    messages = [
        _make_message(role="user", text="first prompt", msg_index=0, when=t0),
        _make_message(role="assistant", text="first response", msg_index=1, when=t1),
        _make_message(role="user", text="anchor prompt body", msg_index=2, when=t2),
        _make_message(role="assistant", text="anchor response", msg_index=3, when=t3),
    ]
    chat_path = _write_chat(chats_dir, chat_filename, messages)
    anchor_msg_id = messages[2]["id"]

    target_file = working_dir / "module.py"
    target_file.write_text("post-edit content\n", encoding="utf-8")
    _seed_edit_record(
        session_id=session_id,
        path=str(target_file),
        pre_content="pre-edit content\n",
        post_content="post-edit content\n",
        when=t2 + timedelta(milliseconds=500),
    )
    return chat_path, anchor_msg_id, target_file


def _issue_preview_token(
    chat_filename: str, session_id: str, at_message_index: int
) -> str:
    """Run the preview endpoint to acquire a fork_and_rewind-scoped token."""
    handler = _make_handler({
        "scope": "fork_and_rewind",
        "chat_file": chat_filename,
        "session_id": session_id,
        "at_message_index": at_message_index,
    })
    engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
    assert handler.status == 200, f"preview returned status={handler.status} body={handler.body}"
    return handler.body["confirm_token"]


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_fork_and_rewind_happy_path_returns_envelope_and_reverts_file(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """The atomic transaction lands both axes: file reverts to pre_content
    AND a fork chat is created at the anchor. The envelope carries the
    Slice 10 keys."""
    chat_path, anchor_msg_id, target_file = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handled is True
    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    assert body["new_chat_id"] == "parent-chat FORK.json"
    assert body["new_chat_name"] == "parent-chat FORK"
    assert body["anchor_text"] == "anchor prompt body"
    assert body["parent_chat_id"] == "parent-chat.json"
    assert body["anchor_message_id"] == anchor_msg_id
    assert body["anchor_message_index"] == 2
    assert body["reverted_count"] == 1
    assert body["failed_count"] == 0
    assert isinstance(body["timestamp_iso"], str) and body["timestamp_iso"]

    # File axis: the target file was rolled back to pre_content.
    assert target_file.read_text(encoding="utf-8") == "pre-edit content\n"

    # Fork axis: a new chat file landed on disk with the fork_provenance
    # sentinel as the first message.
    fork_path = isolated_chats_dir / "parent-chat FORK.json"
    assert fork_path.exists()
    fork_messages = load_chat_messages(fork_path)[1]
    assert isinstance(fork_messages, list)
    assert fork_messages[0]["role"] == "fork_provenance"
    assert fork_messages[0]["metadata"]["parent_chat_id"] == "parent-chat.json"


def test_fork_and_rewind_drift_skips_file_and_reports(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """Track-3 S6b: when the target file was edited out-of-band it DRIFTS -- the
    file axis skips it (NOT clobbered) and reports it in skipped_drifted with
    failed_count 0; the fork axis still lands. Mutant: old folded model -> 1."""
    chat_path, anchor_msg_id, target_file = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    # USER edits the target out-of-band -> on-disk != recorded post_content -> DRIFT.
    target_file.write_text("user hand-edit\n", encoding="utf-8")
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handled is True
    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    assert body["reverted_count"] == 0
    assert body["failed_count"] == 0                 # MUTANT: old folded model -> 1
    assert body["skipped_drifted_count"] == 1
    assert len(body["skipped_drifted"]) == 1
    assert body["skipped_drifted"][0]["path"].endswith(target_file.name)
    assert body["skipped_drifted"][0]["reason"] == "skipped_drifted"
    # No clobber: user's hand-edit survives.
    assert target_file.read_text(encoding="utf-8") == "user hand-edit\n"
    # Fork axis still landed -- derive the fork path from the response body,
    # NOT a hardcoded filename literal (Fold 2 robustness).
    assert body["new_chat_id"]
    assert (isolated_chats_dir / body["new_chat_id"]).exists()


def test_fork_and_rewind_writes_parent_chat_ide_event(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """The parent chat receives a fork_and_rewind ide_event row at
    transaction commit so Slice 12b persistence wiring can reconstruct
    the warning pill from chat-load state."""
    chat_path, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handler.status == 200
    body = handler.body
    assert isinstance(body["ide_event_id"], str) and body["ide_event_id"]

    # The parent chat now carries the original 4 messages + appended
    # ide_event row. The parent chat is NOT truncated (spec section
    # 5.3 keeps the original history intact).
    persisted = load_chat_messages(chat_path)[1]
    assert len(persisted) == 5
    event = persisted[-1]
    assert event.get("ide_event_type") == "fork_and_rewind"
    metadata = event.get("metadata") or {}
    assert metadata["scope"] == "fork_and_rewind"
    assert metadata["anchor_message_index"] == 2
    assert metadata["anchor_message_id"] == anchor_msg_id
    assert metadata["new_chat_id"] == "parent-chat FORK.json"
    assert metadata["new_chat_name"] == "parent-chat FORK"
    assert metadata["reverted_count"] == 1


def test_fork_and_rewind_parent_chat_not_truncated(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """Spec section 5.3: the parent chat's pre-anchor and post-anchor
    messages stay intact. Only the new fork carries the truncated branch."""
    chat_path, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)
    assert handler.status == 200

    persisted = load_chat_messages(chat_path)[1]
    # Original 4 message rows survive; only the ide_event row is appended.
    msg_rows = [m for m in persisted if m.get("role") in ("user", "assistant")]
    assert len(msg_rows) == 4
    assert msg_rows[2]["id"] == anchor_msg_id


# ---------------------------------------------------------------------------
# Atomicity / partial-state
# ---------------------------------------------------------------------------


def test_fork_and_rewind_partial_state_when_fork_axis_fails(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """If create_fork raises after the revert axis lands, the response
    is HTTP 500 with code=partial_state and revert_succeeded=True so the
    UI can surface the partial outcome explicitly."""
    chat_path, anchor_msg_id, target_file = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    # Force create_fork to raise so we can observe the partial-state
    # envelope shape and confirm the revert axis still landed.
    def _raising_create_fork(*args, **kwargs):
        raise RuntimeError("simulated fork failure for partial-state test")

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    with mock.patch(
        "server.engine_rebuild.fork_engine.create_fork",
        side_effect=_raising_create_fork,
    ):
        engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handler.status == 500
    body = handler.body
    assert body["ok"] is False
    assert body["code"] == "partial_state"
    assert body["revert_succeeded"] is True
    assert body["reverted_count"] == 1
    assert body["fork_failed"] == "internal"

    # Revert axis landed even though the response is an error.
    assert target_file.read_text(encoding="utf-8") == "pre-edit content\n"


def test_fork_and_rewind_partial_state_names_anchor_not_found(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """A malformed anchor_message_id surfaces fork_failed='anchor_not_found'."""
    _, _, target_file = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": "msg_not_in_parent",
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handler.status == 500
    body = handler.body
    assert body["code"] == "partial_state"
    assert body["fork_failed"] == "anchor_not_found"
    assert body["revert_succeeded"] is True
    # Revert axis still landed.
    assert target_file.read_text(encoding="utf-8") == "pre-edit content\n"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "missing_field",
    [
        "parent_chat_id",
        "anchor_message_id",
        "session_id",
        "confirm_token",
    ],
)
def test_fork_and_rewind_validation_rejects_missing_field(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
    missing_field: str,
) -> None:
    """Missing required fields return HTTP 400 with code=validation."""
    _, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)
    payload = {
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    }
    payload.pop(missing_field)

    handler = _make_handler(payload)
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handler.status == 400
    body = handler.body
    assert body["ok"] is False
    assert body["code"] == "validation"


def test_fork_and_rewind_validation_rejects_negative_message_index(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """at_message_index must be a non-negative int."""
    _, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)
    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": -1,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "validation"


# ---------------------------------------------------------------------------
# Token validation
# ---------------------------------------------------------------------------


def test_fork_and_rewind_rejects_token_issued_for_different_scope(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """A confirm_token issued for scope='rewind' cannot be replayed on
    the Fork+Rewind route (stale_confirm_token / HTTP 409)."""
    _, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    # Issue a token under scope=rewind instead of scope=fork_and_rewind.
    preview_handler = _make_handler({
        "scope": "rewind",
        "chat_file": "parent-chat.json",
        "session_id": isolated_session,
        "at_message_index": 2,
    })
    engine_rebuild_revert.handle_post(preview_handler, PREVIEW_PATH)
    rewind_token = preview_handler.body["confirm_token"]

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": rewind_token,
    })
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handler.status == 409
    assert handler.body["code"] == "stale_confirm_token"


def test_fork_and_rewind_token_is_single_use(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """A confirm_token is consumed on first call; a second call with the
    same token returns 409 stale_confirm_token."""
    _, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)

    body = {
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    }
    first = _make_handler(body)
    engine_rebuild_revert.handle_post(first, FORK_AND_REWIND_PATH)
    assert first.status == 200

    # Reset the on-disk artifacts so the second call is structurally
    # capable of succeeding -- the only reason it should fail is the
    # consumed token.
    (isolated_chats_dir / "parent-chat FORK.json").unlink(missing_ok=True)

    second = _make_handler(body)
    engine_rebuild_revert.handle_post(second, FORK_AND_REWIND_PATH)
    assert second.status == 409
    assert second.body["code"] == "stale_confirm_token"


# ---------------------------------------------------------------------------
# Track-3 S4 refusal tripwire (fork-and-rewind endpoint)
# ---------------------------------------------------------------------------


def test_fork_and_rewind_uncoupled_root_refuses_ambiguous_root_409(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
    monkeypatch,
) -> None:
    """With state UNcoupled (project_uuid empty -- the startup default) the
    coupling guard refuses; the fork-and-rewind endpoint must return HTTP 409 +
    code 'ambiguous_root', NOT 500. EXECUTED MUTANT: reverting the step-1 fork
    mapping fix (code='revert_failed'/500) makes this assert 409/ambiguous_root
    and FAIL."""
    _, anchor_msg_id, _ = _seeded_chat_and_file(
        isolated_chats_dir, isolated_working_dir, isolated_session,
        chat_filename="parent-chat.json",
    )
    token = _issue_preview_token("parent-chat.json", isolated_session, 2)
    # Override the autouse coupling AFTER the token is issued: empty
    # project_uuid -> coupling_ok False at the fork revert-axis entry.
    monkeypatch.setattr(_shared_state.state, "project_uuid", "", raising=False)

    handler = _make_handler({
        "parent_chat_id": "parent-chat.json",
        "anchor_message_id": anchor_msg_id,
        "session_id": isolated_session,
        "chat_file": "parent-chat.json",
        "at_message_index": 2,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)
    assert handler.status == 409
    assert handler.body["code"] == "ambiguous_root"
