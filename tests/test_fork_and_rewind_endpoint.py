"""BUG-3-prime regression tests for the Fork+Rewind backend route.

Covers the filtered-vs-raw index divergence fix: the frontend now sends
``anchor_message_id`` (the persistent ``msg.id``) instead of
``at_message_index`` (a filtered DOM position that diverges from the raw
chat-file array when ide_event rows are interleaved).

These tests exercise the HTTP surface using the _StubHandler pattern
established in ``test_fork_and_rewind_route.py``. They are intentionally
narrowly scoped: only the BUG-3-prime path is tested here; the broader
happy-path and atomicity coverage lives in ``test_fork_and_rewind_route.py``.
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
from server.routes import engine_rebuild_revert
from server.routes import engine_rebuild_revert_execute
from server.routes import engine_rebuild_revert_fork
from server.routes.engine_rebuild_revert import (
    FORK_AND_REWIND_PATH,
    PREVIEW_PATH,
)


# ---------------------------------------------------------------------------
# Infrastructure (mirrors test_fork_and_rewind_route.py)
# ---------------------------------------------------------------------------


class _StubHandler:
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
) -> FileEditRecord:
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=when.isoformat(),
        path=path,
        operation="edit",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=False,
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
    sid = f"fnr-bug3prime-{uuid.uuid4().hex}"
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


def _issue_preview_token_by_id(
    chat_filename: str, session_id: str, anchor_message_id: str
) -> str:
    """Issue a fork_and_rewind confirm token using anchor_message_id only.

    BUG-3-prime path: preview body carries ``anchor_message_id`` without
    ``at_message_index``. The token stores ``at_message_index=None``; the
    execute-side check passes because ``None != None`` is ``False``.
    """
    handler = _make_handler({
        "scope": "fork_and_rewind",
        "chat_file": chat_filename,
        "session_id": session_id,
        "anchor_message_id": anchor_message_id,
    })
    engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
    assert handler.status == 200, (
        f"preview returned status={handler.status} body={handler.body}"
    )
    return handler.body["confirm_token"]


# ---------------------------------------------------------------------------
# BUG-3-prime: anchor_message_id in execute body (no at_message_index)
# ---------------------------------------------------------------------------


def test_fork_and_rewind_executes_with_anchor_message_id_only(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """Execute body carries ``anchor_message_id`` with no ``at_message_index``.

    BUG-3-prime fix: the route resolves the persistent message id to the raw
    chat-file index server-side so the revert axis anchors correctly even when
    ide_event rows are interleaved before the anchor in the chat file.
    """
    t0 = datetime(2026, 5, 15, 10, 0, 0, tzinfo=timezone.utc)
    messages = [
        {"id": "a1", "role": "user",
         "content": [{"type": "text", "text": "first prompt"}],
         "timestamp": t0.isoformat()},
        {"id": "a2", "role": "assistant",
         "content": [{"type": "text", "text": "first response"}],
         "timestamp": (t0 + timedelta(seconds=1)).isoformat()},
        {"id": "a3", "role": "user",
         "content": [{"type": "text", "text": "anchor prompt body"}],
         "timestamp": (t0 + timedelta(seconds=2)).isoformat()},
        {"id": "a4", "role": "assistant",
         "content": [{"type": "text", "text": "post-anchor response"}],
         "timestamp": (t0 + timedelta(seconds=3)).isoformat()},
    ]
    _write_chat(isolated_chats_dir, "chat.json", messages)

    target_file = isolated_working_dir / "module.py"
    target_file.write_text("post-edit\n", encoding="utf-8")
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="pre-edit\n",
        post_content="post-edit\n",
        when=t0 + timedelta(seconds=2, milliseconds=500),
    )

    token = _issue_preview_token_by_id("chat.json", isolated_session, "a3")

    handler = _make_handler({
        "parent_chat_id": "chat.json",
        "anchor_message_id": "a3",
        "session_id": isolated_session,
        "chat_file": "chat.json",
        "confirm_token": token,
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handled is True
    assert handler.status == 200, f"body={handler.body}"
    body = handler.body
    assert body["ok"] is True
    assert body["reverted_count"] == 1
    assert target_file.read_text(encoding="utf-8") == "pre-edit\n"


def test_fork_and_rewind_deletes_file_created_after_anchor(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """DATA-LOSS tripwire (Bug D parity for fork-and-rewind, 2026-06-14).

    A file CREATED after the anchor and later MODIFIED must be DELETED by
    fork-and-rewind (reverted to its OLDEST record = is_create, pre_content=""),
    NOT resurrected with its latest content.

    Mutant Proof (ADR-019 / ADR-022): the pre-fix code passed bare paths to
    ``_redux_compute_revert_diff``, which re-fetches ``most_recent_for_path`` ->
    picks the MODIFY record -> restores its ``pre_content`` -> the file REAPPEARS.
    This test FAILS against that mutant (file still exists with "v1") and PASSES
    against the fix (file deleted). A single-record path cannot catch the bug
    (oldest == most_recent), so this path deliberately carries TWO records.
    """
    t0 = datetime(2026, 6, 14, 10, 0, 0, tzinfo=timezone.utc)
    messages = [
        {"id": "a1", "role": "user",
         "content": [{"type": "text", "text": "anchor prompt"}],
         "timestamp": t0.isoformat()},
        {"id": "a2", "role": "assistant",
         "content": [{"type": "text", "text": "creates then modifies the file"}],
         "timestamp": (t0 + timedelta(seconds=1)).isoformat()},
        {"id": "a3", "role": "user",
         "content": [{"type": "text", "text": "post-anchor follow-up"}],
         "timestamp": (t0 + timedelta(seconds=3)).isoformat()},
    ]
    _write_chat(isolated_chats_dir, "chat.json", messages)

    created_file = isolated_working_dir / "created.txt"
    created_file.write_text("v2\n", encoding="utf-8")

    # OLDEST record: the file was CREATED after the anchor (pre_content="" ->
    # the correct revert is a DELETE).
    get_default_edit_log().record(FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=isolated_session,
        timestamp_iso=(t0 + timedelta(seconds=1, milliseconds=200)).isoformat(),
        path=str(created_file),
        operation="edit",
        pre_content="",
        pre_content_hash=compute_content_hash(""),
        post_content_hash=compute_content_hash("v1\n"),
        is_create=True,
    ))
    # LATER MODIFY (same path): most_recent_for_path picks THIS -- the
    # resurrection trap (its pre_content "v1\n" would be restored by old code).
    _seed_edit_record(
        session_id=isolated_session,
        path=str(created_file),
        pre_content="v1\n",
        post_content="v2\n",
        when=t0 + timedelta(seconds=2),
    )

    token = _issue_preview_token_by_id("chat.json", isolated_session, "a1")
    handler = _make_handler({
        "parent_chat_id": "chat.json",
        "anchor_message_id": "a1",
        "session_id": isolated_session,
        "chat_file": "chat.json",
        "confirm_token": token,
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handled is True
    assert handler.status == 200, f"body={handler.body}"
    assert handler.body["ok"] is True
    # THE TRIPWIRE: a file created after the anchor must be DELETED, not
    # resurrected. Pre-fix (most_recent selection) leaves it on disk with "v1\n".
    assert not created_file.exists(), (
        "RESURRECTION REGRESSION: a file created after the anchor still exists "
        f"with content {created_file.read_text(encoding='utf-8')!r} after "
        "fork-and-rewind -- it under-reverted to most_recent_for_path instead "
        "of deleting per the oldest (is_create) record."
    )


def test_fork_and_rewind_resolves_anchor_past_interleaved_ide_event(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """BUG-3-prime regression: anchor resolves to correct raw index when an
    ide_event row is interleaved before the anchor message.

    Raw chat layout:
      index 0: b1 (user)
      index 1: ev (ide_event)  -- hidden from DOM; shifts filtered indices
      index 2: b2 (assistant)
      index 3: b3 (user)       <- anchor target (filtered DOM index 2)
      index 4: b4 (assistant)

    Old code: execute body sent ``at_message_index=2`` (filtered DOM pos for b3)
    -> route used raw index 2 (b2) as anchor -> wrong revert window.

    Fixed code: execute body sends ``anchor_message_id="b3"`` -> route resolves
    to raw index 3 -> correct revert window (records at or after b3.timestamp).
    """
    t0 = datetime(2026, 5, 15, 11, 0, 0, tzinfo=timezone.utc)
    messages = [
        {"id": "b1", "role": "user",
         "content": [{"type": "text", "text": "first prompt"}],
         "timestamp": t0.isoformat()},
        {"id": "ev", "role": "ide_event", "ide_event_type": "og_revert",
         "content": [{"type": "text", "text": "prior og_revert event"}],
         "timestamp": (t0 + timedelta(seconds=1)).isoformat()},
        {"id": "b2", "role": "assistant",
         "content": [{"type": "text", "text": "first response"}],
         "timestamp": (t0 + timedelta(seconds=2)).isoformat()},
        {"id": "b3", "role": "user",
         "content": [{"type": "text", "text": "anchor prompt body"}],
         "timestamp": (t0 + timedelta(seconds=3)).isoformat()},
        {"id": "b4", "role": "assistant",
         "content": [{"type": "text", "text": "post-anchor response"}],
         "timestamp": (t0 + timedelta(seconds=4)).isoformat()},
    ]
    _write_chat(isolated_chats_dir, "interleaved.json", messages)

    target_file = isolated_working_dir / "service.py"
    target_file.write_text("post-edit\n", encoding="utf-8")
    # Seed the record at b3's timestamp so it falls inside the anchor window.
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="pre-edit\n",
        post_content="post-edit\n",
        when=t0 + timedelta(seconds=3, milliseconds=200),
    )

    token = _issue_preview_token_by_id("interleaved.json", isolated_session, "b3")

    handler = _make_handler({
        "parent_chat_id": "interleaved.json",
        "anchor_message_id": "b3",
        "session_id": isolated_session,
        "chat_file": "interleaved.json",
        "confirm_token": token,
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handled is True
    assert handler.status == 200, f"body={handler.body}"
    body = handler.body
    assert body["ok"] is True
    # The record was seeded after b3's timestamp so it falls inside the
    # anchor window; the revert axis must find and restore it.
    assert body["reverted_count"] == 1
    assert target_file.read_text(encoding="utf-8") == "pre-edit\n"
